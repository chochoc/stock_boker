"""
多券商账户配置加载模块
职责：
1. 从 accounts.yaml 加载券商账户配置
2. 解析每家券商的 QMT 路径、账号、会话 ID、风控参数
3. 提供类型安全的配置访问接口
"""
from __future__ import annotations

from pathlib import Path

import yaml
from loguru import logger

from src.config.settings import settings
from src.models.broker_account import BrokerAccount
from src.models.risk_config import RiskConfig


def load_accounts(config_path: Path | None = None) -> list[BrokerAccount]:
    """
    从 accounts.yaml 加载券商账户配置

    参数:
        config_path: YAML 文件路径，默认使用 settings.accounts_full_path

    返回:
        list[BrokerAccount] — 所有配置的券商账户列表

    异常:
        FileNotFoundError: 配置文件不存在
        yaml.YAMLError: YAML 格式错误
    """
    path = config_path or settings.accounts_full_path
    if not path.exists():
        raise FileNotFoundError(f"券商账户配置文件不存在: {path}")

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    brokers_raw = raw.get("brokers", [])
    if not brokers_raw:
        logger.warning(f"accounts.yaml 中未找到 brokers 配置: {path}")
        return []

    accounts: list[BrokerAccount] = []
    for item in brokers_raw:
        risk_raw = item.pop("risk", {})
        risk_config = RiskConfig(**risk_raw) if risk_raw else RiskConfig()

        account = BrokerAccount(
            broker_id=item["broker_id"],
            broker_name=item["broker_name"],
            account_id=item["account_id"],
            account_type=item.get("account_type", "STOCK"),
            qmt_path=item["qmt_path"],
            session_id=item["session_id"],
            is_active=item.get("is_active", True),
            note=item.get("note"),
            # 风控参数从 risk 子配置映射
            max_single_amount=risk_config.max_single_amount,
            max_daily_amount=risk_config.max_daily_amount,
            max_consecutive_rejects=risk_config.max_consecutive_rejects,
            max_slippage_rate=risk_config.max_slippage_rate,
            circuit_break_duration=risk_config.circuit_break_duration,
        )
        accounts.append(account)
        logger.debug(f"加载券商配置: {account.broker_name} ({account.broker_id}), "
                      f"session={account.session_id}, active={account.is_active}")

    logger.info(f"共加载 {len(accounts)} 家券商配置")
    return accounts


def get_accounts_map(config_path: Path | None = None) -> dict[str, BrokerAccount]:
    """
    加载券商配置并返回 broker_id → BrokerAccount 的字典

    返回: dict[str, BrokerAccount]
    """
    accounts = load_accounts(config_path)
    return {a.broker_id: a for a in accounts}
