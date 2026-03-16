"""
盘后数据清算模块
职责：
1. 每交易日 15:30 自动触发（由 APScheduler 调度）
2. 并发拉取 N 家券商的资产、持仓、当日成交数据
3. 计算当日盈亏（与前一交易日总资产对比）
4. 生成综合汇总 + 各券商独立明细
5. 持久化到 daily_settlement + position 表
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.models.position import Position
from src.models.settlement import DailySettlement
from src.repositories.position_repository import position_repository
from src.repositories.settlement_repository import settlement_repository
from src.utils.logger import settlement_logger


class SettlementService:
    """
    盘后清算服务

    调度方式（在 main.py 中配置 APScheduler）：
        scheduler.add_job(
            settlement_service.run_daily_settlement,
            trigger='cron', hour=15, minute=30,
            day_of_week='mon-fri',
            misfire_grace_time=3600
        )
    """

    def __init__(self):
        self._executor = ThreadPoolExecutor(
            max_workers=settings.THREAD_POOL_SIZE,
            thread_name_prefix="settlement",
        )

    def run_daily_settlement(self) -> dict:
        """执行每日盘后清算（主入口）"""
        trade_date = datetime.now().strftime("%Y-%m-%d")
        logger.info(f"📊 开始盘后清算: {trade_date}")

        from src.core.broker_manager import broker_manager
        connected = broker_manager.get_connected_brokers()

        if not connected:
            logger.warning("无已连接券商，跳过清算")
            return {"trade_date": trade_date, "status": "skipped", "reason": "no_brokers"}

        # 并发拉取各券商数据
        futures = {}
        for broker_id in connected:
            future = self._executor.submit(
                self._fetch_single_broker, broker_id, trade_date
            )
            futures[future] = broker_id

        settlements: dict[str, DailySettlement] = {}
        for future in as_completed(futures, timeout=60):
            broker_id = futures[future]
            try:
                settlement = future.result()
                if settlement is not None:
                    settlements[broker_id] = settlement
            except Exception as e:
                logger.error(f"❌ {broker_id} 清算数据拉取失败: {e}")

        if not settlements:
            logger.error("所有券商清算数据拉取失败")
            return {"trade_date": trade_date, "status": "failed"}

        # 计算盈亏
        for broker_id, s in settlements.items():
            self._calculate_daily_pnl(broker_id, s)

        # 持久化
        for broker_id, s in settlements.items():
            settlement_repository.upsert(s)
            if s.positions:
                position_repository.batch_upsert(s.positions)

        # 综合汇总
        aggregate = self._aggregate_all(settlements)

        result = {
            "trade_date": trade_date,
            "aggregate": aggregate,
            "brokers": {bid: s for bid, s in settlements.items()},
        }

        # 生成报告
        report = self.generate_report(result)
        settlement_logger.info(report)

        logger.info(
            f"📊 清算完成: 总资产=¥{aggregate.get('total_asset', 0):,.2f}, "
            f"日盈亏=¥{aggregate.get('daily_pnl', 0):+,.2f}"
        )
        return result

    def _fetch_single_broker(self, broker_id: str, trade_date: str) -> DailySettlement | None:
        """拉取单个券商的盘后数据"""
        from src.core.broker_manager import broker_manager

        trader = broker_manager.get_trader(broker_id)
        account = broker_manager.get_account(broker_id)
        config = broker_manager.get_config(broker_id)

        if trader is None or account is None:
            return None

        broker_name = config.broker_name if config else broker_id

        # 重试机制
        for attempt in range(settings.SETTLEMENT_RETRY):
            try:
                return self._do_fetch(trader, account, broker_id, broker_name, trade_date)
            except Exception as e:
                logger.warning(
                    f"{broker_id} 清算数据拉取失败 (attempt {attempt + 1}/"
                    f"{settings.SETTLEMENT_RETRY}): {e}"
                )
                if attempt == settings.SETTLEMENT_RETRY - 1:
                    # 记录风控事件
                    from src.repositories.risk_repository import risk_repository
                    from src.models.risk_config import RiskEvent
                    risk_repository.insert(RiskEvent(
                        broker_id=broker_id,
                        trade_date=trade_date,
                        event_type="settlement_failed",
                        event_detail=f"清算数据拉取失败: {e}",
                        severity="high",
                    ))
                    return None
        return None

    def _do_fetch(self, trader, account, broker_id: str, broker_name: str, trade_date: str) -> DailySettlement:
        """实际拉取数据"""
        # 查询资产
        asset = trader.query_stock_asset(account)
        cash = getattr(asset, "cash", 0.0) or 0.0
        frozen_cash = getattr(asset, "frozen_cash", 0.0) or 0.0
        market_value = getattr(asset, "market_value", 0.0) or 0.0
        total_asset = getattr(asset, "total_asset", 0.0) or 0.0

        # 查询持仓
        raw_positions = trader.query_stock_positions(account) or []
        positions: list[Position] = []
        for p in raw_positions:
            vol = getattr(p, "volume", 0) or 0
            if vol <= 0:
                continue
            open_price = getattr(p, "open_price", 0.0) or 0.0
            mkt_price = getattr(p, "market_price", 0.0) or 0.0
            mkt_value = getattr(p, "market_value", 0.0) or (vol * mkt_price)
            pnl = (mkt_price - open_price) * vol if open_price > 0 else 0.0
            pnl_rate = pnl / (open_price * vol) if open_price > 0 and vol > 0 else 0.0

            positions.append(Position(
                broker_id=broker_id,
                trade_date=trade_date,
                stock_code=getattr(p, "stock_code", ""),
                stock_name=getattr(p, "stock_name", None),
                volume=vol,
                can_use_volume=getattr(p, "can_use_volume", 0) or 0,
                frozen_volume=getattr(p, "frozen_volume", 0) or 0,
                open_price=open_price,
                market_price=mkt_price,
                market_value=mkt_value,
                profit_loss=pnl,
                profit_loss_rate=pnl_rate,
            ))

        # 查询当日委托统计
        raw_orders = trader.query_stock_orders(account) or []
        total_orders = len(raw_orders)
        filled = sum(1 for o in raw_orders if getattr(o, "order_status", 0) == 8)
        rejected = sum(1 for o in raw_orders if getattr(o, "order_status", 0) == 9)

        total_buy = 0.0
        total_sell = 0.0
        for o in raw_orders:
            traded_vol = getattr(o, "traded_volume", 0) or 0
            traded_price = getattr(o, "traded_price", 0.0) or 0.0
            amt = traded_vol * traded_price
            direction = getattr(o, "order_type", 0)
            # xtconstant.STOCK_BUY = 23, STOCK_SELL = 24
            if direction == 23:
                total_buy += amt
            elif direction == 24:
                total_sell += amt

        return DailySettlement(
            broker_id=broker_id,
            broker_name=broker_name,
            trade_date=trade_date,
            total_asset=total_asset,
            cash=cash,
            frozen_cash=frozen_cash,
            market_value=market_value,
            daily_profit_loss=0.0,  # 下一步计算
            daily_profit_loss_rate=0.0,
            total_buy_amount=total_buy,
            total_sell_amount=total_sell,
            total_orders=total_orders,
            filled_orders=filled,
            rejected_orders=rejected,
            positions=positions,
            settlement_time=datetime.now(),
        )

    def _calculate_daily_pnl(self, broker_id: str, current: DailySettlement) -> None:
        """计算当日盈亏"""
        prev = settlement_repository.find_previous_date(broker_id, current.trade_date)
        if prev is None:
            current.daily_profit_loss = 0.0
            current.daily_profit_loss_rate = 0.0
            return

        prev_total = prev.get("total_asset", 0.0)
        if prev_total <= 0:
            current.daily_profit_loss = 0.0
            current.daily_profit_loss_rate = 0.0
            return

        current.daily_profit_loss = current.total_asset - prev_total
        current.daily_profit_loss_rate = current.daily_profit_loss / prev_total

    def _aggregate_all(self, settlements: dict[str, DailySettlement]) -> dict:
        """生成综合汇总"""
        total_asset = sum(s.total_asset for s in settlements.values())
        total_cash = sum(s.cash for s in settlements.values())
        total_mkt = sum(s.market_value for s in settlements.values())
        total_pnl = sum(s.daily_profit_loss for s in settlements.values())
        total_orders = sum(s.total_orders for s in settlements.values())

        # 计算综合盈亏率（需要前一日总资产）
        prev_total = total_asset - total_pnl if total_pnl != 0 else total_asset
        pnl_rate = total_pnl / prev_total if prev_total > 0 else 0.0

        return {
            "total_asset": total_asset,
            "total_cash": total_cash,
            "total_market_value": total_mkt,
            "daily_pnl": total_pnl,
            "daily_pnl_rate": pnl_rate,
            "total_orders": total_orders,
        }

    def generate_report(self, settlement_data: dict) -> str:
        """生成纯文本清算报告"""
        agg = settlement_data.get("aggregate", {})
        brokers = settlement_data.get("brokers", {})
        trade_date = settlement_data.get("trade_date", "")

        lines = [
            "═" * 50,
            f"盘后清算报告 — {trade_date}",
            "═" * 50,
            "",
            "【综合汇总】",
            f"  总资产:       ¥{agg.get('total_asset', 0):>15,.2f}",
            f"  可用资金:     ¥{agg.get('total_cash', 0):>15,.2f}",
            f"  持仓市值:     ¥{agg.get('total_market_value', 0):>15,.2f}",
            f"  当日盈亏:     ¥{agg.get('daily_pnl', 0):>+15,.2f} "
            f"({agg.get('daily_pnl_rate', 0):+.2%})",
            f"  当日委托:     {agg.get('total_orders', 0)} 笔",
            "",
        ]

        for broker_id, s in brokers.items():
            lines.append("─" * 50)
            lines.append(f"【{s.broker_name}】{broker_id}")
            lines.append(
                f"  可用: ¥{s.cash:,.2f} | 市值: ¥{s.market_value:,.2f} | "
                f"总资产: ¥{s.total_asset:,.2f}"
            )
            lines.append(
                f"  盈亏: ¥{s.daily_profit_loss:+,.2f} ({s.daily_profit_loss_rate:+.2%})"
            )
            lines.append(
                f"  委托: {s.total_orders}笔 (成交{s.filled_orders} / 废单{s.rejected_orders})"
            )

            if s.positions:
                lines.append("  持仓:")
                for p in s.positions:
                    name = p.stock_name or ""
                    lines.append(
                        f"    {p.stock_code} {name:<6} "
                        f"{p.volume}股 成本¥{p.open_price:.2f} "
                        f"现价¥{p.market_price:.2f} "
                        f"盈亏¥{p.profit_loss:+,.2f}({p.profit_loss_rate:+.2%})"
                    )
            lines.append("")

        lines.append("═" * 50)
        return "\n".join(lines)


# 全局单例
settlement_service = SettlementService()
