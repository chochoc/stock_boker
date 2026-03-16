"""
xtquant 回调处理器
职责：
1. 实现 XtQuantTraderCallback 接口
2. 将回调事件转发给 OrderTracker（双重确认的事件驱动端）
3. 处理连接断开事件
4. 每个 broker 一个独立的 CallbackHandler 实例
"""
from __future__ import annotations

from loguru import logger

from src.models.enums import OrderStatus
from src.utils.logger import audit_logger

try:
    from xtquant.xttrader import XtQuantTraderCallback
except ImportError:
    # 开发环境可能未安装 xtquant，提供基类占位
    class XtQuantTraderCallback:  # type: ignore[no-redef]
        pass


# xtquant 内部状态码 → OrderStatus 映射
_STATUS_MAP: dict[int, OrderStatus] = {
    0: OrderStatus.UNREPORTED,
    1: OrderStatus.WAIT_REPORTING,
    2: OrderStatus.REPORTED,
    3: OrderStatus.REPORTED_CANCEL,
    4: OrderStatus.PARTSUCC_CANCEL,
    5: OrderStatus.PART_CANCEL,
    6: OrderStatus.CANCELLED,
    7: OrderStatus.PART_SUCC,
    8: OrderStatus.SUCCEEDED,
    9: OrderStatus.JUNK,
}


class CallbackHandler(XtQuantTraderCallback):
    """
    xtquant 回调处理器

    每个 BrokerClient 注册一个独立的 CallbackHandler 实例，
    通过构造器绑定 broker_id，实现回调事件与券商账户的关联。
    """

    def __init__(self, broker_id: str):
        super().__init__()
        self._broker_id = broker_id

    @property
    def broker_id(self) -> str:
        return self._broker_id

    def on_disconnected(self) -> None:
        """连接断开回调"""
        logger.error(f"🔴 {self._broker_id} 连接断开")
        # 延迟导入避免循环依赖
        from src.core.broker_manager import broker_manager
        broker_manager.on_broker_disconnected(self._broker_id)

    def on_stock_order(self, order) -> None:
        """委托状态变化回调"""
        order_id = order.order_id
        raw_status = order.order_status
        traded_volume = getattr(order, "traded_volume", 0) or 0
        traded_price = getattr(order, "traded_price", 0.0) or 0.0

        status = _STATUS_MAP.get(raw_status)
        if status is None:
            logger.warning(f"{self._broker_id} 未知委托状态码: {raw_status}, "
                           f"order_id={order_id}")
            return

        audit_logger.info(
            f"[CALLBACK] broker={self._broker_id} order={order_id} "
            f"status={status.name} traded_vol={traded_volume} traded_price={traded_price}"
        )

        from src.core.order_tracker import order_tracker
        order_tracker.update_from_callback(
            broker_id=self._broker_id,
            order_id=order_id,
            status=status,
            traded_volume=traded_volume,
            traded_price=traded_price,
        )

    def on_stock_deal(self, deal) -> None:
        """成交回调（每笔成交推送一次）"""
        order_id = deal.order_id
        traded_volume = getattr(deal, "traded_volume", 0) or 0
        traded_price = getattr(deal, "traded_price", 0.0) or 0.0

        audit_logger.info(
            f"[DEAL] broker={self._broker_id} order={order_id} "
            f"traded_vol={traded_volume} traded_price={traded_price}"
        )

        from src.core.order_tracker import order_tracker
        order_tracker.update_from_callback(
            broker_id=self._broker_id,
            order_id=order_id,
            status=None,  # 成交回调不改变状态，仅更新成交数据
            traded_volume=traded_volume,
            traded_price=traded_price,
        )

    def on_order_error(self, order_error) -> None:
        """报单失败错误回调"""
        order_id = getattr(order_error, "order_id", 0)
        error_id = getattr(order_error, "error_id", -1)
        error_msg = getattr(order_error, "error_msg", "unknown")

        logger.error(
            f"❌ {self._broker_id} 报单失败: order_id={order_id}, "
            f"error_id={error_id}, msg={error_msg}"
        )
        audit_logger.info(
            f"[ORDER_ERROR] broker={self._broker_id} order={order_id} "
            f"error_id={error_id} msg={error_msg}"
        )

        from src.core.order_tracker import order_tracker
        order_tracker.update_from_callback(
            broker_id=self._broker_id,
            order_id=order_id,
            status=OrderStatus.JUNK,
        )

    def on_cancel_error(self, cancel_error) -> None:
        """撤单失败回调"""
        order_id = getattr(cancel_error, "order_id", 0)
        error_id = getattr(cancel_error, "error_id", -1)
        error_msg = getattr(cancel_error, "error_msg", "unknown")

        # 已全部成交导致的撤单失败属于正常情况
        logger.warning(
            f"⚠️ {self._broker_id} 撤单失败: order_id={order_id}, "
            f"error_id={error_id}, msg={error_msg}"
        )

    def on_account_status(self, status) -> None:
        """账户状态变化回调"""
        logger.info(f"📋 {self._broker_id} 账户状态变化: {status}")
