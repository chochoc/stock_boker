"""
Position — 持仓实体
对应数据库表: position
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class Position(BaseModel):
    """
    持仓实体
    每日盘后全量快照，记录各账户各股票的持仓状态
    """
    id: int | None = None

    # 关联信息
    broker_id: str
    trade_date: str         # "YYYY-MM-DD"

    # 股票信息
    stock_code: str
    stock_name: str | None = None

    # 持仓数据
    volume: int
    can_use_volume: int
    frozen_volume: int = 0

    # 成本与市值
    open_price: float
    market_price: float
    market_value: float

    # 盈亏
    profit_loss: float
    profit_loss_rate: float

    created_at: datetime | None = None
