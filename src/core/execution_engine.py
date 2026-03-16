"""
并发极速下单引擎
职责：
1. 接收 SplitAllocation 列表
2. 通过 ThreadPoolExecutor 向 N 个 QMT 终端并发提交委托
3. 收集每路委托的即时返回（order_id）
4. 将委托结果交给 OrderTracker 追踪终态
"""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.models.enums import OrderDirection, OrderStatus
from src.models.order import OrderRequest, OrderResult
from src.models.split_allocation import SplitAllocation
from src.repositories.order_repository import order_repository
from src.utils.logger import audit_logger

try:
    from xtquant import xtconstant
except ImportError:
    xtconstant = None  # type: ignore[assignment]


class ExecutionEngine:
    """
    并发极速下单引擎

    使用 ThreadPoolExecutor(max_workers=3) 并发下单。
    每路下单是独立线程，互不阻塞。
    xt_trader.order_stock() 是同步调用，平均耗时 5~20ms。
    """

    def __init__(self):
        self._executor = ThreadPoolExecutor(
            max_workers=settings.THREAD_POOL_SIZE,
            thread_name_prefix="order_exec",
        )

    def execute_concurrent(
        self,
        request: OrderRequest,
        allocations: list[SplitAllocation],
    ) -> list[OrderResult]:
        """
        并发向多个券商提交委托

        返回: list[OrderResult] — 每个分配项对应一条
        """
        request_id = request.request_id or str(uuid.uuid4())
        request.request_id = request_id

        # 过滤掉 is_skipped 的分配
        active = [a for a in allocations if not a.is_skipped]
        if not active:
            logger.warning("无有效分配项，跳过下单")
            return []

        start_time = datetime.now()

        # 并发提交
        futures = {}
        for alloc in active:
            future = self._executor.submit(
                self._submit_single_order, alloc.broker_id, request, alloc, request_id
            )
            futures[future] = alloc.broker_id

        results: list[OrderResult] = []
        for future in as_completed(futures, timeout=settings.FUND_QUERY_TIMEOUT_S):
            broker_id = futures[future]
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                logger.error(f"❌ {broker_id} 下单异常: {e}")
                results.append(OrderResult(
                    broker_id=broker_id,
                    request_id=request_id,
                    order_id=-1,
                    stock_code=request.stock_code,
                    direction=request.direction.value,
                    order_price=request.price,
                    order_volume=0,
                    status=OrderStatus.JUNK.value,
                    status_name=OrderStatus.JUNK.name,
                    reject_reason=str(e),
                ))

        elapsed_ms = (datetime.now() - start_time).total_seconds() * 1000

        # 持久化
        order_repository.batch_insert(results)

        success_count = sum(1 for r in results if r.order_id > 0)
        logger.info(
            f"⚡ 并发下单完成: {success_count}/{len(results)}路成功, "
            f"耗时 {elapsed_ms:.0f}ms"
        )
        return results

    def _submit_single_order(
        self,
        broker_id: str,
        request: OrderRequest,
        allocation: SplitAllocation,
        request_id: str,
    ) -> OrderResult:
        """向单个券商提交委托（线程池内执行）"""
        from src.core.broker_manager import broker_manager

        trader = broker_manager.get_trader(broker_id)
        account = broker_manager.get_account(broker_id)

        if trader is None or account is None:
            return OrderResult(
                broker_id=broker_id,
                request_id=request_id,
                order_id=-2,
                stock_code=request.stock_code,
                direction=request.direction.value,
                order_price=request.price,
                order_volume=allocation.allocated_volume,
                status=OrderStatus.JUNK.value,
                status_name=OrderStatus.JUNK.name,
                reject_reason="无有效连接",
                buy_percentage=allocation.buy_percentage,
                invest_amount=allocation.invest_amount,
                allocated_volume=allocation.allocated_volume,
            )

        # 确定 xtquant 常量
        if xtconstant is not None:
            xt_direction = (
                xtconstant.STOCK_BUY
                if request.direction == OrderDirection.BUY
                else xtconstant.STOCK_SELL
            )
            xt_price_type = xtconstant.FIX_PRICE
        else:
            xt_direction = 23 if request.direction == OrderDirection.BUY else 24
            xt_price_type = 11

        submit_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

        try:
            order_id = trader.order_stock(
                account=account,
                stock_code=request.stock_code,
                order_type=xt_direction,
                order_volume=allocation.allocated_volume,
                price_type=xt_price_type,
                price=request.price,
                strategy_name=request.strategy_name,
                order_remark=f"split_{broker_id}_{request_id[:8]}",
            )
        except Exception as e:
            logger.error(f"❌ {broker_id} order_stock 异常: {e}")
            order_id = -3

        # 判断结果
        if order_id > 0:
            status = OrderStatus.UNREPORTED
            reject_reason = None
        else:
            status = OrderStatus.JUNK
            error_map = {-1: "网络异常", -2: "未登录", -3: "其他错误"}
            reject_reason = error_map.get(order_id, f"未知错误码: {order_id}")

        result = OrderResult(
            broker_id=broker_id,
            request_id=request_id,
            order_id=order_id,
            stock_code=request.stock_code,
            direction=request.direction.value,
            order_price=request.price,
            order_volume=allocation.allocated_volume,
            status=status.value,
            status_name=status.name,
            reject_reason=reject_reason,
            submit_time=submit_time,
            buy_percentage=allocation.buy_percentage,
            invest_amount=allocation.invest_amount,
            allocated_volume=allocation.allocated_volume,
        )

        audit_logger.info(
            f"[ORDER] broker={broker_id} stock={request.stock_code} "
            f"dir={request.direction.value} vol={allocation.allocated_volume} "
            f"price={request.price:.2f} order_id={order_id}"
        )
        return result

    def cancel_order(self, broker_id: str, order_id: int) -> bool:
        """撤销单笔委托"""
        from src.core.broker_manager import broker_manager

        trader = broker_manager.get_trader(broker_id)
        account = broker_manager.get_account(broker_id)
        if trader is None or account is None:
            logger.error(f"撤单失败: {broker_id} 无有效连接")
            return False

        try:
            result = trader.cancel_order_stock(account, order_id)
            if result > 0:
                audit_logger.info(f"[CANCEL] broker={broker_id} order={order_id} 撤单请求成功")
                return True
            else:
                logger.warning(f"撤单失败: broker={broker_id} order={order_id} result={result}")
                return False
        except Exception as e:
            logger.error(f"撤单异常: broker={broker_id} order={order_id} error={e}")
            return False


# 全局单例
execution_engine = ExecutionEngine()
