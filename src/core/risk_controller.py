"""
风控熔断模块
职责：
1. 下单前校验（pre_check）：拦截违反风控规则的委托
2. 下单后校验（post_check）：检测成交结果异常
3. 每个账户独立的熔断机制：触发后仅停该账户
4. 自动恢复：熔断持续 N 秒后自动解除（可配置）
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.models.broker_account import BrokerAccount
from src.models.enums import OrderDirection, OrderStatus
from src.models.order import OrderResult
from src.models.risk_config import RiskConfig, RiskEvent
from src.repositories.risk_repository import risk_repository


class RiskController:
    """
    风控熔断控制器

    每个账户独立维护以下状态：
    - consecutive_rejects: 连续废单计数
    - daily_traded_amount: 日内累计交易额
    - is_fused: 是否已熔断
    - fuse_time: 熔断触发时间
    - fuse_reason: 熔断原因
    - daily_fuse_count: 日内熔断次数
    """

    def __init__(self):
        self._states: dict[str, dict] = {}
        self._configs: dict[str, RiskConfig] = {}
        self._lock = threading.Lock()

    def initialize(self, broker_configs: dict[str, BrokerAccount]) -> None:
        """初始化各账户的风控状态和配置"""
        for broker_id, account in broker_configs.items():
            config = RiskConfig(
                max_single_amount=account.max_single_amount,
                max_daily_amount=account.max_daily_amount,
                max_consecutive_rejects=account.max_consecutive_rejects,
                max_slippage_rate=account.max_slippage_rate,
                circuit_break_duration=account.circuit_break_duration,
            )
            self._configs[broker_id] = config
            self._states[broker_id] = {
                "consecutive_rejects": 0,
                "daily_traded_amount": 0.0,
                "is_fused": False,
                "fuse_time": None,
                "fuse_reason": None,
                "daily_fuse_count": 0,
            }
            logger.debug(
                f"风控初始化: {broker_id} — 单笔限额={config.max_single_amount:,.0f}, "
                f"日限额={config.max_daily_amount:,.0f}, "
                f"最大连续废单={config.max_consecutive_rejects}"
            )

        logger.info(f"风控控制器初始化完成: {len(broker_configs)} 个账户")

    def pre_check(
        self,
        broker_id: str,
        stock_code: str,
        price: float,
        volume: int,
        direction: OrderDirection,
    ) -> tuple[bool, str | None]:
        """
        下单前风控校验

        返回: (passed: bool, reason: str | None)
        """
        with self._lock:
            state = self._states.get(broker_id)
            config = self._configs.get(broker_id)

        if state is None or config is None:
            return True, None  # 未配置风控的账户放行

        # 1. 熔断检查
        if state["is_fused"]:
            return False, f"account fused: {state.get('fuse_reason', 'unknown')}"

        # 2. 交易时段检查
        now = datetime.now()
        current_time = now.strftime("%H:%M")
        if current_time < config.trading_start or current_time > config.trading_end:
            if not config.allow_pre_market:
                return False, (
                    f"outside trading hours: {current_time} "
                    f"not in [{config.trading_start}, {config.trading_end}]"
                )

        # 3. 单笔金额检查
        amount = price * volume
        max_single = min(config.max_single_amount, settings.GLOBAL_MAX_SINGLE_AMOUNT)
        if amount > max_single:
            self._record_event(
                broker_id, "amount_exceed",
                f"单笔金额 {amount:,.2f} > 限额 {max_single:,.2f}",
                severity="warning",
                stock_code=stock_code, amount=amount,
            )
            return False, f"single amount exceed: {amount:,.2f} > {max_single:,.2f}"

        # 4. 日累计检查
        with self._lock:
            daily_total = state["daily_traded_amount"] + amount
        if daily_total > config.max_daily_amount:
            self._record_event(
                broker_id, "daily_exceed",
                f"日累计 {daily_total:,.2f} > 限额 {config.max_daily_amount:,.2f}",
                severity="warning",
                stock_code=stock_code, amount=amount,
            )
            return False, f"daily amount exceed: {daily_total:,.2f} > {config.max_daily_amount:,.2f}"

        # 5. 连续废单检查
        if state["consecutive_rejects"] >= config.max_consecutive_rejects:
            return False, f"consecutive rejects: {state['consecutive_rejects']}"

        return True, None

    def post_check(self, broker_id: str, order_result: OrderResult) -> None:
        """下单后风控校验"""
        config = self._configs.get(broker_id)
        if config is None:
            return

        status = OrderStatus(order_result.status)

        if status == OrderStatus.SUCCEEDED or status == OrderStatus.PART_SUCC:
            # 成交 — 累加交易额，重置废单计数
            traded_amount = order_result.traded_amount
            with self._lock:
                state = self._states.get(broker_id, {})
                state["daily_traded_amount"] = state.get("daily_traded_amount", 0.0) + traded_amount
                state["consecutive_rejects"] = 0

            # 检查滑点
            if order_result.slippage is not None:
                if abs(order_result.slippage) > config.max_slippage_rate:
                    self._record_event(
                        broker_id, "slippage_exceed",
                        f"滑点 {order_result.slippage:+.3%} > 限额 {config.max_slippage_rate:.1%}",
                        severity="warning",
                        stock_code=order_result.stock_code,
                        amount=order_result.traded_amount,
                        order_id=order_result.order_id,
                    )

        elif status == OrderStatus.JUNK:
            # 废单 — 递增计数
            with self._lock:
                state = self._states.get(broker_id, {})
                state["consecutive_rejects"] = state.get("consecutive_rejects", 0) + 1
                count = state["consecutive_rejects"]

            if count >= config.max_consecutive_rejects:
                self._trigger_circuit_break(
                    broker_id,
                    f"consecutive_rejects={count}",
                )

    def _trigger_circuit_break(self, broker_id: str, reason: str) -> None:
        """触发熔断"""
        config = self._configs.get(broker_id)
        with self._lock:
            state = self._states.get(broker_id, {})
            state["is_fused"] = True
            state["fuse_time"] = time.time()
            state["fuse_reason"] = reason
            state["daily_fuse_count"] = state.get("daily_fuse_count", 0) + 1
            daily_count = state["daily_fuse_count"]

        logger.error(f"🔴 {broker_id} 熔断: {reason} (日内第 {daily_count} 次)")

        self._record_event(
            broker_id, "circuit_break",
            f"触发熔断: {reason}",
            severity="critical",
        )

        # 自动恢复
        if config and config.auto_recover and daily_count < config.max_daily_fuses:
            duration = config.circuit_break_duration
            timer = threading.Timer(duration, self._auto_recover, args=[broker_id])
            timer.daemon = True
            timer.start()
            logger.info(f"⏰ {broker_id} 将在 {duration}s 后自动恢复")
        elif config and daily_count >= config.max_daily_fuses:
            logger.error(
                f"🔴 {broker_id} 日内熔断 {daily_count} 次，已达上限 "
                f"{config.max_daily_fuses}，不再自动恢复"
            )

    def _auto_recover(self, broker_id: str) -> None:
        """自动恢复"""
        with self._lock:
            state = self._states.get(broker_id, {})
            if not state.get("is_fused"):
                return
            state["is_fused"] = False
            state["consecutive_rejects"] = 0
            state["fuse_reason"] = None

        logger.info(f"🟢 {broker_id} 熔断自动恢复")

        self._record_event(
            broker_id, "circuit_recover",
            "熔断自动恢复",
            severity="info",
        )

    def is_fused(self, broker_id: str) -> bool:
        """检查指定账户是否已熔断"""
        with self._lock:
            state = self._states.get(broker_id, {})
            return state.get("is_fused", False)

    def get_available_brokers(self) -> list[str]:
        """获取当前可用（未熔断）的 broker_id 列表"""
        with self._lock:
            return [
                bid for bid, state in self._states.items()
                if not state.get("is_fused", False)
            ]

    def reset_daily(self) -> None:
        """每日重置（次日 00:00 调用）"""
        with self._lock:
            for broker_id, state in self._states.items():
                state["daily_traded_amount"] = 0.0
                state["consecutive_rejects"] = 0
                state["daily_fuse_count"] = 0
                state["is_fused"] = False
                state["fuse_reason"] = None

        logger.info("🔄 风控日重置完成")

    def _record_event(
        self,
        broker_id: str,
        event_type: str,
        detail: str,
        severity: str = "warning",
        stock_code: str | None = None,
        amount: float | None = None,
        order_id: int | None = None,
    ) -> None:
        """记录风控事件到数据库"""
        event = RiskEvent(
            broker_id=broker_id,
            trade_date=datetime.now().strftime("%Y-%m-%d"),
            event_type=event_type,
            event_detail=detail,
            severity=severity,
            trigger_stock_code=stock_code,
            trigger_amount=amount,
            trigger_order_id=order_id,
        )
        try:
            risk_repository.insert(event)
        except Exception as e:
            logger.error(f"记录风控事件失败: {e}")


# 全局单例
risk_controller = RiskController()
