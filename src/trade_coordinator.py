"""
交易协调器
职责：
1. 编排完整的交易流程（资金查询 → 拆单 → 风控 → 下单 → 追踪）
2. 作为外部调用的唯一入口
3. 处理各环节之间的异常传递和回滚
"""
from __future__ import annotations

import uuid
from datetime import datetime

from loguru import logger

from src.models.enums import OrderDirection, OrderStatus
from src.models.order import OrderRequest, OrderResult
from src.core.fund_monitor import fund_monitor
from src.core.split_engine import split_engine
from src.core.execution_engine import execution_engine
from src.core.order_tracker import order_tracker
from src.utils.logger import audit_logger


class TradeCoordinator:
    """
    交易协调器 — 系统对外暴露的唯一交易入口

    使用方式：
        coordinator = TradeCoordinator()
        results = coordinator.execute_trade(
            stock_code="601398.SH",
            price=5.00,
            direction="BUY",
            buy_percentage=0.10
        )
    """

    def execute_trade(
        self,
        stock_code: str,
        price: float,
        direction: str = "BUY",
        price_upper: float | None = None,
        price_lower: float | None = None,
        buy_percentage: float = 1.0,
    ) -> list[OrderResult]:
        """
        执行完整的多账户独立比例交易

        完整流程:
        1. 构建 OrderRequest
        2. query_all_funds() — 获取真实可用资金
        3. calculate_split() — 各账户独立计算
        4. pre_check() — 逐账户风控校验
        5. execute_concurrent() — 并发下单
        6. track_orders() — 双重确认追踪
        7. post_check() — 成交后风控检查
        8. 返回结果
        """
        # 1. 构建 OrderRequest
        request_id = str(uuid.uuid4())
        order_direction = OrderDirection(direction)

        request = OrderRequest(
            stock_code=stock_code,
            direction=order_direction,
            price=price,
            price_upper=price_upper,
            price_lower=price_lower,
            buy_percentage=buy_percentage,
            request_id=request_id,
            created_at=datetime.now(),
        )

        logger.info(
            f"📋 开始交易: {stock_code} @{price:.2f} {direction} "
            f"buy_pct={buy_percentage:.0%} request_id={request_id[:8]}"
        )

        # 2. 获取真实资金
        funds = fund_monitor.query_all_funds()
        if not funds:
            logger.error("无可用资金数据，终止交易")
            return []

        # 3. 各账户独立计算买入量
        allocations = split_engine.calculate_split(
            stock_code=stock_code,
            price=price,
            funds=funds,
            direction=order_direction,
            buy_percentage=buy_percentage,
        )
        if not allocations:
            logger.warning("拆单结果为空（所有账户均不足 1 手），终止交易")
            return []

        # 4. 逐账户风控校验
        from src.core.risk_controller import risk_controller
        passed_allocations = []
        for alloc in allocations:
            passed, reason = risk_controller.pre_check(
                broker_id=alloc.broker_id,
                stock_code=stock_code,
                price=price,
                volume=alloc.allocated_volume,
                direction=order_direction,
            )
            if passed:
                passed_allocations.append(alloc)
            else:
                logger.warning(
                    f"🚫 {alloc.broker_id} 风控拦截: {reason}, "
                    f"该账户不参与本次交易"
                )

        if not passed_allocations:
            logger.error("所有账户均被风控拦截，终止交易")
            return []

        # 5. 并发极速下单
        order_results = execution_engine.execute_concurrent(request, passed_allocations)
        if not order_results:
            logger.error("下单结果为空，终止交易")
            return []

        # 6. 订单状态闭环追踪
        order_results = order_tracker.track_orders(order_results, request)

        # 7. 成交后风控检查
        for r in order_results:
            risk_controller.post_check(broker_id=r.broker_id, order_result=r)

        # 8. 返回结果
        success = sum(1 for r in order_results if r.status == OrderStatus.SUCCEEDED.value)
        total_traded = sum(r.traded_amount for r in order_results)

        audit_logger.info(
            f"[TRADE_DONE] request={request_id[:8]} stock={stock_code} "
            f"成功={success}/{len(order_results)} 总成交额=¥{total_traded:,.2f}"
        )
        logger.info(
            f"🏁 交易完成: {stock_code} 成功={success}/{len(order_results)} "
            f"总成交额=¥{total_traded:,.2f}"
        )
        return order_results

    def cancel_all_pending(self) -> list[OrderResult]:
        """撤销所有进行中的委托"""
        from src.repositories.order_repository import order_repository

        active_orders = order_repository.find_active_orders()
        results: list[OrderResult] = []

        for order in active_orders:
            broker_id = order["broker_id"]
            order_id = order["order_id"]
            success = execution_engine.cancel_order(broker_id, order_id)
            logger.info(
                f"撤单 {broker_id}:{order_id} → {'成功' if success else '失败'}"
            )

        return results

    def get_trade_summary(self, request_id: str) -> dict:
        """获取指定交易请求的汇总信息"""
        from src.repositories.order_repository import order_repository

        orders = order_repository.find_by_request_id(request_id)
        if not orders:
            return {"request_id": request_id, "status": "not_found"}

        total_volume = sum(o.get("traded_volume", 0) for o in orders)
        total_amount = sum(o.get("traded_amount", 0.0) for o in orders)
        statuses = [o.get("status_name", "") for o in orders]

        return {
            "request_id": request_id,
            "order_count": len(orders),
            "total_traded_volume": total_volume,
            "total_traded_amount": total_amount,
            "statuses": statuses,
            "orders": orders,
        }


# 全局单例
trade_coordinator = TradeCoordinator()
