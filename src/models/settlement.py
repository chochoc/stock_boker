"""
DailySettlement — 盘后清算实体
对应数据库表: daily_settlement
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from src.models.position import Position


class DailySettlement(BaseModel):
    """
    盘后清算实体
    每交易日收盘后每个账户一条记录
    """
    id: int | None = None

    # 关联信息
    broker_id: str
    broker_name: str
    trade_date: str

    # 资金概况
    total_asset: float
    cash: float
    frozen_cash: float
    market_value: float

    # 当日盈亏
    daily_profit_loss: float
    daily_profit_loss_rate: float

    # 当日交易统计
    total_buy_amount: float = 0.0
    total_sell_amount: float = 0.0
    total_orders: int = 0
    filled_orders: int = 0
    rejected_orders: int = 0

    # 持仓明细
    positions: list[Position] = []

    # 清算元数据
    settlement_time: datetime | None = None
    data_source: str = "xtquant"

    created_at: datetime | None = None
