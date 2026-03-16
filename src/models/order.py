"""
OrderRequest — 下单请求实体
OrderResult — 委托结果实体
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from src.models.enums import OrderDirection, PriceType


class OrderRequest(BaseModel):
    """
    下单请求实体（用户输入 → 系统处理后的标准化请求）
    不对应数据库表，仅作为内存传递对象
    """
    # 股票信息
    stock_code: str
    stock_name: str | None = None

    # 委托参数
    direction: OrderDirection
    price: float
    price_upper: float | None = None
    price_lower: float | None = None
    price_type: PriceType = PriceType.LIMIT

    # 买入比例控制
    buy_percentage: float = 1.0  # 0.0~1.0, 如 0.10 表示 10%

    # 元数据
    strategy_name: str = "multi_broker"
    request_id: str | None = None
    created_at: datetime | None = None


class OrderResult(BaseModel):
    """
    委托结果实体
    对应数据库表: order_log
    """
    id: int | None = None

    # 关联信息
    broker_id: str
    request_id: str | None = None

    # 委托标识
    order_id: int
    order_sysid: str | None = None

    # 股票信息
    stock_code: str
    direction: str

    # 委托参数
    order_price: float
    order_volume: int

    # 成交结果
    traded_volume: int = 0
    traded_price: float = 0.0
    traded_amount: float = 0.0

    # 状态
    status: int
    status_name: str = ""
    reject_reason: str | None = None

    # 拆单分配信息
    buy_percentage: float | None = None
    invest_amount: float | None = None
    allocated_volume: int | None = None

    # 滑点记录
    slippage: float | None = None
    slippage_amount: float | None = None

    # 时间线
    submit_time: str | None = None
    first_deal_time: datetime | None = None
    terminal_time: datetime | None = None
    tracking_duration_ms: float | None = None

    # 确认方式
    confirmed_by: str | None = None

    created_at: datetime | None = None
    updated_at: datetime | None = None
