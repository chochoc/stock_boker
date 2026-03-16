"""
枚举定义
所有系统级枚举集中定义，确保全局一致性
"""
from enum import Enum, IntEnum


class OrderDirection(str, Enum):
    """交易方向"""
    BUY = "BUY"
    SELL = "SELL"


class OrderStatus(IntEnum):
    """
    委托状态枚举
    映射自 xtconstant 的 ORDER_* 常量，确保与底层 API 一一对应
    """
    UNREPORTED = 0          # 未报
    WAIT_REPORTING = 1      # 待报
    REPORTED = 2            # 已报（已被交易所接受）
    REPORTED_CANCEL = 3     # 已报待撤
    PARTSUCC_CANCEL = 4     # 部成待撤
    PART_CANCEL = 5         # 部撤（部分成交后撤销剩余）
    CANCELLED = 6           # 已撤
    PART_SUCC = 7           # 部成（部分成交，仍在挂单）
    SUCCEEDED = 8           # 已成（全部成交）
    JUNK = 9                # 废单（被交易所/柜台拒绝）

    @property
    def is_terminal(self) -> bool:
        """是否为终态（不会再变化的状态）"""
        return self in (
            OrderStatus.PART_CANCEL,
            OrderStatus.CANCELLED,
            OrderStatus.SUCCEEDED,
            OrderStatus.JUNK,
        )

    @property
    def is_active(self) -> bool:
        """是否为活跃状态（仍在等待成交或撤单）"""
        return not self.is_terminal


class BrokerStatus(str, Enum):
    """券商通道连接状态"""
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    ERROR = "error"
    FUSED = "fused"


class PriceType(str, Enum):
    """委托价格类型"""
    LIMIT = "LIMIT"
    MARKET_SH_5 = "MARKET_SH_5"
    MARKET_SZ_5 = "MARKET_SZ_5"
    MARKET_PEER = "MARKET_PEER"


class RiskEventType(str, Enum):
    """风控事件类型"""
    AMOUNT_EXCEED = "amount_exceed"
    DAILY_EXCEED = "daily_exceed"
    CONSECUTIVE_REJECT = "consecutive_reject"
    SLIPPAGE_EXCEED = "slippage_exceed"
    FUND_ANOMALY = "fund_anomaly"
    CONNECTION_LOST = "connection_lost"
    CIRCUIT_BREAK = "circuit_break"
    CIRCUIT_RECOVER = "circuit_recover"
