"""
BrokerAccount — 券商账户实体
对应数据库表: broker_account
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class BrokerAccount(BaseModel):
    """
    券商账户实体
    每个 QMT 终端实例对应一条记录
    """
    id: int | None = None

    # 账户标识
    broker_id: str
    broker_name: str
    account_id: str
    account_type: str = "STOCK"

    # QMT 连接参数
    qmt_path: str
    session_id: int

    # 连接状态
    status: str = "disconnected"
    last_connected_at: datetime | None = None
    last_error: str | None = None
    reconnect_count: int = 0

    # 风控参数（每个账户独立配置）
    max_single_amount: float = 500000.0
    max_daily_amount: float = 5000000.0
    max_consecutive_rejects: int = 3
    max_slippage_rate: float = 0.02
    circuit_break_duration: int = 1800

    # 管理字段
    is_active: bool = True
    note: str | None = None

    created_at: datetime | None = None
    updated_at: datetime | None = None
