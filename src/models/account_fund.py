"""
AccountFund — 账户资金快照实体
对应数据库表: fund_snapshot
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class AccountFund(BaseModel):
    """
    账户资金快照实体
    每次资金查询产生一条快照记录，作为计算的唯一绝对基数
    """
    id: int | None = None

    # 关联账户
    broker_id: str

    # 核心资金数据（来自 xt_trader.query_stock_asset() 的原始返回值）
    cash: float             # ★ 可用资金（元）
    frozen_cash: float      # 冻结资金
    market_value: float     # 持仓市值
    total_asset: float      # 总资产

    # 快照元数据
    snapshot_time: datetime
    query_latency_ms: float
    is_valid: bool = True
    invalid_reason: str | None = None

    # 波动校验
    prev_cash: float | None = None
    cash_change_rate: float | None = None

    created_at: datetime | None = None
