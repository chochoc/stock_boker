"""
SplitAllocation — 拆单分配结果实体
SplitEngine → ExecutionEngine 的传递对象
"""
from __future__ import annotations

from pydantic import BaseModel


class SplitAllocation(BaseModel):
    """
    拆单分配结果实体
    不对应数据库表，作为 SplitEngine → ExecutionEngine 的传递对象
    拆单完成后随 OrderResult 一同持久化到 order_log
    """
    # 账户标识
    broker_id: str
    account_id: str

    # 资金信息
    available_cash: float
    buy_percentage: float   # 用户指定的买入比例（0.0~1.0）

    # 分配结果（各账户独立计算: invest_amount = available_cash × buy_percentage）
    invest_amount: float    # 投入金额
    allocated_volume: int   # 分配的股数 = floor(invest_amount / price / 100) × 100
    allocated_amount: float # 分配金额 = allocated_volume × price

    # 分配状态
    is_skipped: bool = False
    skip_reason: str | None = None
