"""
全局配置模块
职责：
1. 从 .env 文件加载环境变量
2. 提供全局单例 settings 对象
"""
from pydantic_settings import BaseSettings
from pathlib import Path


class Settings(BaseSettings):
    """全局配置，字段值优先从环境变量/.env 加载"""

    # ==================== 系统配置 ====================
    ENV: str = "development"
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent

    # ==================== 数据库配置 ====================
    DB_PATH: str = "data/trade.db"
    DB_WAL_MODE: bool = True
    DB_BUSY_TIMEOUT: int = 5000

    # ==================== 日志配置 ====================
    LOG_LEVEL: str = "DEBUG"
    LOG_DIR: str = "logs"
    LOG_ROTATION: str = "10 MB"
    LOG_RETENTION: str = "30 days"

    # ==================== 交易配置 ====================
    THREAD_POOL_SIZE: int = 3
    ORDER_TRACK_INTERVAL_MS: int = 500
    ORDER_TRACK_TIMEOUT_S: int = 60
    FUND_QUERY_TIMEOUT_S: int = 10

    # ==================== 风控全局配置 ====================
    GLOBAL_MAX_SINGLE_AMOUNT: float = 1000000.0
    FUND_ANOMALY_THRESHOLD: float = 0.10

    # ==================== 清算配置 ====================
    SETTLEMENT_TIME: str = "15:30"
    SETTLEMENT_RETRY: int = 3

    # ==================== accounts.yaml 路径 ====================
    ACCOUNTS_CONFIG_PATH: str = "config/accounts.yaml"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
    }

    @property
    def db_full_path(self) -> Path:
        """数据库文件的绝对路径"""
        return self.BASE_DIR / self.DB_PATH

    @property
    def log_full_dir(self) -> Path:
        """日志目录的绝对路径"""
        return self.BASE_DIR / self.LOG_DIR

    @property
    def accounts_full_path(self) -> Path:
        """accounts.yaml 的绝对路径"""
        return self.BASE_DIR / self.ACCOUNTS_CONFIG_PATH


# 全局单例
settings = Settings()
