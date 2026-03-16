"""
RiskConfig — 风控配置实体
RiskEvent — 风控事件实体
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class RiskConfig(BaseModel):
    """
    风控配置实体
    不对应独立数据库表，内嵌于 BrokerAccount 的风控字段
    可从 accounts.yaml 加载覆盖
    """
    # 金额限制
    max_single_amount: float = 500000.0
    max_daily_amount: float = 5000000.0
    max_position_ratio: float = 0.8

    # 废单控制
    max_consecutive_rejects: int = 3
    reject_count_reset_interval: int = 300

    # 滑点控制
    max_slippage_rate: float = 0.02
    slippage_action: str = "cancel"

    # 熔断参数
    circuit_break_duration: int = 1800
    auto_recover: bool = True
    max_daily_fuses: int = 3

    # 资金异常检测
    fund_anomaly_threshold: float = 0.10
    fund_anomaly_window: int = 5

    # 交易时间控制
    allow_pre_market: bool = False
    trading_start: str = "09:30"
    trading_end: str = "14:57"


class RiskEvent(BaseModel):
    """
    风控事件实体
    对应数据库表: risk_event
    """
    id: int | None = None

    # 关联信息
    broker_id: str
    trade_date: str

    # 事件信息
    event_type: str
    event_detail: str
    severity: str = "warning"

    # 触发上下文
    trigger_order_id: int | None = None
    trigger_stock_code: str | None = None
    trigger_amount: float | None = None

    # 处置动作
    action_taken: str | None = None
    action_result: str | None = None

    created_at: datetime | None = None
