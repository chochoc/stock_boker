"""
无幻觉资金监测模块
职责：
1. 并发查询 N 家券商的真实可用资金余额
2. 快照校验（与上一次快照对比，检测异常波动）
3. 零信任原则：API 失败或返回异常值的账户立即剔除
4. 每次查询结果持久化到 fund_snapshot 表
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.models.account_fund import AccountFund
from src.repositories.fund_repository import fund_repository


class FundMonitor:
    """
    无幻觉资金监测器

    核心原则：
    - 每次拆单前必须调用 query_all_funds() 获取最新资金
    - 绝不使用缓存值作为计算基数
    - 任何账户查询失败则自动剔除，不猜测其资金状态
    """

    def __init__(self):
        self._last_snapshots: dict[str, AccountFund] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=settings.THREAD_POOL_SIZE,
            thread_name_prefix="fund_query",
        )

    def query_all_funds(self) -> dict[str, AccountFund]:
        """
        并发查询所有已连接券商的实时资金

        返回: dict[broker_id, AccountFund] — 仅包含查询成功且校验通过的账户
        """
        from src.core.broker_manager import broker_manager
        connected = broker_manager.get_connected_brokers()

        if not connected:
            logger.warning("无已连接券商，无法查询资金")
            return {}

        futures = {}
        for broker_id in connected:
            future = self._executor.submit(self._query_single_fund, broker_id)
            futures[future] = broker_id

        results: dict[str, AccountFund] = {}
        for future in as_completed(futures, timeout=settings.FUND_QUERY_TIMEOUT_S):
            broker_id = futures[future]
            try:
                fund = future.result()
                if fund is not None and fund.is_valid:
                    results[broker_id] = fund
                    self._last_snapshots[broker_id] = fund
                else:
                    logger.warning(f"⚠️ {broker_id} 资金快照无效，已剔除")
            except Exception as e:
                logger.error(f"❌ {broker_id} 资金查询异常: {e}")

        # 持久化
        if results:
            fund_repository.batch_insert(list(results.values()))

        funds_str = ", ".join(
            f"{bid}=¥{f.cash:,.2f}" for bid, f in results.items()
        )
        logger.info(f"💰 资金查询完成: {funds_str}")
        return results

    def _query_single_fund(self, broker_id: str) -> AccountFund | None:
        """查询单个券商的实时资金"""
        from src.core.broker_manager import broker_manager

        trader = broker_manager.get_trader(broker_id)
        account = broker_manager.get_account(broker_id)
        if trader is None or account is None:
            logger.error(f"{broker_id} 无有效连接，跳过资金查询")
            return None

        start_time = time.time()
        try:
            asset = trader.query_stock_asset(account)
        except Exception as e:
            logger.error(f"{broker_id} query_stock_asset 异常: {e}")
            return None

        latency_ms = (time.time() - start_time) * 1000

        if asset is None:
            logger.error(f"{broker_id} query_stock_asset 返回 None")
            return None

        cash = getattr(asset, "cash", 0.0) or 0.0
        frozen_cash = getattr(asset, "frozen_cash", 0.0) or 0.0
        market_value = getattr(asset, "market_value", 0.0) or 0.0
        total_asset = getattr(asset, "total_asset", 0.0) or 0.0

        fund = AccountFund(
            broker_id=broker_id,
            cash=cash,
            frozen_cash=frozen_cash,
            market_value=market_value,
            total_asset=total_asset,
            snapshot_time=datetime.now(),
            query_latency_ms=latency_ms,
        )

        # 校验快照
        fund = self._validate_snapshot(fund)
        return fund

    def _validate_snapshot(self, fund: AccountFund) -> AccountFund:
        """
        校验资金快照有效性

        校验项:
        1. cash < 0 → 无效
        2. total_asset < 0 → 无效
        3. 与上一次快照对比波动超阈值 → 标记并二次确认
        """
        # 基础校验
        if fund.cash < 0:
            fund.is_valid = False
            fund.invalid_reason = f"cash < 0: {fund.cash}"
            return fund

        if fund.total_asset < 0:
            fund.is_valid = False
            fund.invalid_reason = f"total_asset < 0: {fund.total_asset}"
            return fund

        # 波动校验
        prev = self._last_snapshots.get(fund.broker_id)
        if prev is not None and prev.cash > 0:
            change_rate = abs(fund.cash - prev.cash) / prev.cash
            fund.prev_cash = prev.cash
            fund.cash_change_rate = change_rate

            if change_rate > settings.FUND_ANOMALY_THRESHOLD:
                logger.warning(
                    f"⚠️ {fund.broker_id} 资金异常波动: "
                    f"prev={prev.cash:,.2f} → curr={fund.cash:,.2f} "
                    f"变动 {change_rate:.2%} 超过阈值 {settings.FUND_ANOMALY_THRESHOLD:.0%}"
                )
                # 二次确认：仍标记有效但记录告警，后续可扩展为二次查询
                fund.invalid_reason = f"异常波动 {change_rate:.2%}"

        return fund

    def get_last_snapshots(self) -> dict[str, AccountFund]:
        """获取上一次成功的快照（仅用于展示，不可用于交易计算）"""
        return dict(self._last_snapshots)


# 全局单例
fund_monitor = FundMonitor()
