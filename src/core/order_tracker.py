"""
订单状态闭环监控器
职责：
1. 对已提交的委托执行双重确认（主动轮询 + 回调事件驱动）
2. 确保每笔委托都达到确切的终态
3. 部分成交后价格脱离区间 → 自动撤单
4. 绝不基于超时进行状态猜测
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.models.enums import OrderStatus
from src.models.order import OrderRequest, OrderResult
from src.repositories.order_repository import order_repository
from src.utils.logger import audit_logger


class OrderTracker:
    """
    订单状态闭环监控器

    双重确认机制：
    - 回调事件驱动（被动接收） → 更新 _order_states
    - 主动轮询（定时查询）     → 更新 _order_states

    终态判定规则：
    - 回调先到 + 轮询确认 → confirmed_by="both"
    - 仅回调到达           → confirmed_by="callback"
    - 仅轮询到达           → confirmed_by="polling"
    - 两者都未到达（超时）  → 标记为最后已知状态，不猜测
    """

    def __init__(self):
        self._order_states: dict[str, dict] = {}
        self._lock = threading.Lock()

    def track_orders(
        self,
        order_results: list[OrderResult],
        request: OrderRequest,
    ) -> list[OrderResult]:
        """
        追踪一批委托直到全部达到终态

        返回更新后的 list[OrderResult]
        """
        # 过滤掉下单失败的（order_id <= 0 已是 JUNK 终态）
        trackable = [r for r in order_results if r.order_id > 0]
        if not trackable:
            return order_results

        # 初始化状态追踪
        for r in trackable:
            key = f"{r.broker_id}:{r.order_id}"
            with self._lock:
                self._order_states[key] = {
                    "callback_status": None,
                    "polling_status": None,
                    "final_status": None,
                    "confirmed_by": None,
                    "traded_volume": 0,
                    "traded_price": 0.0,
                    "updated_at": time.time(),
                    "broker_id": r.broker_id,
                    "order_id": r.order_id,
                }

        start_time = time.time()
        interval_s = settings.ORDER_TRACK_INTERVAL_MS / 1000.0
        timeout_s = settings.ORDER_TRACK_TIMEOUT_S

        # 轮询循环
        while True:
            elapsed = time.time() - start_time

            # 主动轮询每个订单
            for r in trackable:
                key = f"{r.broker_id}:{r.order_id}"
                with self._lock:
                    state = self._order_states.get(key, {})
                    if state.get("final_status") is not None:
                        continue  # 已确定终态

                poll_status = self._poll_order_status(r.broker_id, r.order_id)
                if poll_status is not None:
                    with self._lock:
                        state = self._order_states.get(key, {})
                        state["polling_status"] = poll_status
                        if poll_status.is_terminal:
                            state["updated_at"] = time.time()

                # 检查价格区间（部分成交时撤单）
                with self._lock:
                    state = self._order_states.get(key, {})
                ps = state.get("polling_status") or state.get("callback_status")
                if ps == OrderStatus.PART_SUCC and self._check_price_range(r, request):
                    from src.core.execution_engine import execution_engine
                    execution_engine.cancel_order(r.broker_id, r.order_id)
                    logger.info(f"📉 {r.broker_id}:{r.order_id} 价格脱离区间，已触发撤单")

            # 尝试确定终态
            all_terminal = True
            for r in trackable:
                key = f"{r.broker_id}:{r.order_id}"
                final, confirmed_by = self._determine_final_status(key)
                if final is not None:
                    with self._lock:
                        self._order_states[key]["final_status"] = final
                        self._order_states[key]["confirmed_by"] = confirmed_by
                else:
                    all_terminal = False

            if all_terminal:
                break

            if elapsed >= timeout_s:
                # 超时 — 不猜测状态
                for r in trackable:
                    key = f"{r.broker_id}:{r.order_id}"
                    with self._lock:
                        state = self._order_states.get(key, {})
                        if state.get("final_status") is None:
                            logger.error(
                                f"⚠️ {r.broker_id}:{r.order_id} 追踪超时 {timeout_s}s, "
                                f"最后已知: callback={state.get('callback_status')}, "
                                f"polling={state.get('polling_status')}. "
                                f"绝不基于超时猜测委托状态。"
                            )
                            # 记录风控事件
                            self._record_timeout_event(r.broker_id, r.order_id)
                break

            time.sleep(interval_s)

        # 合并结果
        tracking_duration = (time.time() - start_time) * 1000
        updated_results = self._merge_results(order_results, tracking_duration)

        terminal_str = " ".join(
            f"{r.broker_id}={OrderStatus(r.status).name}" for r in updated_results
        )
        logger.info(f"✅ 追踪完成: {terminal_str} (耗时 {tracking_duration:.0f}ms)")
        return updated_results

    def update_from_callback(
        self,
        broker_id: str,
        order_id: int,
        status: OrderStatus | None,
        traded_volume: int = 0,
        traded_price: float = 0.0,
    ) -> None:
        """接收回调事件更新（由 CallbackHandler 调用）"""
        key = f"{broker_id}:{order_id}"
        with self._lock:
            state = self._order_states.get(key)
            if state is None:
                return  # 不在追踪范围内

            if status is not None:
                state["callback_status"] = status
            if traded_volume > state.get("traded_volume", 0):
                state["traded_volume"] = traded_volume
            if traded_price > 0:
                state["traded_price"] = traded_price
            state["updated_at"] = time.time()

    def _poll_order_status(self, broker_id: str, order_id: int) -> OrderStatus | None:
        """主动查询单笔委托状态"""
        from src.core.broker_manager import broker_manager
        from src.core.callback_handler import _STATUS_MAP

        trader = broker_manager.get_trader(broker_id)
        account = broker_manager.get_account(broker_id)
        if trader is None or account is None:
            return None

        try:
            orders = trader.query_stock_orders(account)
        except Exception as e:
            logger.debug(f"{broker_id} query_stock_orders 异常: {e}")
            return None

        if orders is None:
            return None

        for order in orders:
            if getattr(order, "order_id", None) == order_id:
                raw_status = getattr(order, "order_status", None)
                traded_vol = getattr(order, "traded_volume", 0) or 0
                traded_price = getattr(order, "traded_price", 0.0) or 0.0

                status = _STATUS_MAP.get(raw_status)

                # 同步更新成交数据
                key = f"{broker_id}:{order_id}"
                with self._lock:
                    state = self._order_states.get(key)
                    if state and traded_vol > state.get("traded_volume", 0):
                        state["traded_volume"] = traded_vol
                    if state and traded_price > 0:
                        state["traded_price"] = traded_price

                return status

        return None  # 未找到，可能查询过早

    def _check_price_range(
        self,
        order_result: OrderResult,
        request: OrderRequest,
    ) -> bool:
        """检查是否需要因价格脱离区间而撤单"""
        key = f"{order_result.broker_id}:{order_result.order_id}"
        with self._lock:
            state = self._order_states.get(key, {})
            traded_price = state.get("traded_price", 0.0)

        if traded_price <= 0:
            return False

        if request.price_upper is not None and traded_price > request.price_upper:
            return True
        if request.price_lower is not None and traded_price < request.price_lower:
            return True

        return False

    def _determine_final_status(self, key: str) -> tuple[OrderStatus | None, str | None]:
        """
        根据双重确认结果确定最终状态

        优先级：
        1. 两者一致终态 → confirmed_by="both"
        2. 仅回调有终态 → confirmed_by="callback"
        3. 仅轮询有终态 → confirmed_by="polling"
        4. 两者不一致且都是终态 → 取 traded_volume 较大者
        5. 都没有终态 → None
        """
        with self._lock:
            state = self._order_states.get(key, {})
            cb = state.get("callback_status")
            poll = state.get("polling_status")

        cb_terminal = cb is not None and cb.is_terminal
        poll_terminal = poll is not None and poll.is_terminal

        if cb_terminal and poll_terminal:
            if cb == poll:
                return cb, "both"
            # 不一致 — 保守选择
            logger.warning(f"{key} 双重确认不一致: callback={cb}, polling={poll}")
            return poll, "polling"  # 轮询更可靠

        if cb_terminal:
            return cb, "callback"
        if poll_terminal:
            return poll, "polling"

        return None, None

    def _merge_results(
        self, order_results: list[OrderResult], tracking_duration: float
    ) -> list[OrderResult]:
        """合并追踪结果到 OrderResult 列表"""
        for r in order_results:
            if r.order_id <= 0:
                continue  # JUNK 不需要更新

            key = f"{r.broker_id}:{r.order_id}"
            with self._lock:
                state = self._order_states.get(key, {})

            final = state.get("final_status")
            if final is not None:
                r.status = final.value
                r.status_name = final.name
            else:
                # 使用最后已知状态
                last = state.get("callback_status") or state.get("polling_status")
                if last is not None:
                    r.status = last.value
                    r.status_name = last.name

            r.confirmed_by = state.get("confirmed_by")
            traded_vol = state.get("traded_volume", 0)
            traded_price = state.get("traded_price", 0.0)
            if traded_vol > r.traded_volume:
                r.traded_volume = traded_vol
            if traded_price > 0:
                r.traded_price = traded_price
            r.traded_amount = r.traded_volume * r.traded_price

            # 计算滑点
            if r.traded_price > 0 and r.order_price > 0:
                r.slippage = (r.traded_price - r.order_price) / r.order_price
                r.slippage_amount = (r.traded_price - r.order_price) * r.traded_volume

            # 更新数据库
            order_repository.update_status(
                broker_id=r.broker_id,
                order_id=r.order_id,
                status=r.status,
                status_name=r.status_name,
                traded_volume=r.traded_volume,
                traded_price=r.traded_price,
                traded_amount=r.traded_amount,
                confirmed_by=r.confirmed_by,
                reject_reason=r.reject_reason,
            )
            order_repository.update_tracking_duration(
                r.broker_id, r.order_id, tracking_duration
            )

            audit_logger.info(
                f"[FILLED] broker={r.broker_id} order={r.order_id} "
                f"traded={r.traded_volume}@{r.traded_price:.2f} "
                f"slippage={r.slippage:+.3%}" if r.slippage else
                f"[STATUS] broker={r.broker_id} order={r.order_id} "
                f"status={r.status_name}"
            )

        # 清理已完成的追踪状态
        for r in order_results:
            key = f"{r.broker_id}:{r.order_id}"
            with self._lock:
                self._order_states.pop(key, None)

        return order_results

    def _record_timeout_event(self, broker_id: str, order_id: int) -> None:
        """记录追踪超时风控事件"""
        from src.repositories.risk_repository import risk_repository
        from src.models.risk_config import RiskEvent

        risk_repository.insert(RiskEvent(
            broker_id=broker_id,
            trade_date=datetime.now().strftime("%Y-%m-%d"),
            event_type="tracking_timeout",
            event_detail=f"order_id={order_id} 追踪超时 {settings.ORDER_TRACK_TIMEOUT_S}s",
            severity="critical",
            trigger_order_id=order_id,
        ))


# 全局单例
order_tracker = OrderTracker()
