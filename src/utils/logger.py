"""
日志系统
职责：
1. 基于 loguru 的分级日志输出
2. 文件轮转（10MB/文件，保留 30 天）
3. 独立审计日志（trade.log）记录所有交易操作
4. 独立错误日志（error.log）
5. 独立清算日志（settlement.log）
"""
import sys
from pathlib import Path

from loguru import logger

from src.config.settings import settings


def setup_logger() -> None:
    """
    初始化日志系统

    日志文件结构:
    logs/
    ├── app.log           # 全量日志 (DEBUG 及以上)
    ├── error.log         # 仅 ERROR 及以上
    ├── trade.log         # 交易审计日志 (下单/成交/撤单)
    └── settlement.log    # 清算报告日志
    """
    # 移除默认 handler
    logger.remove()

    log_dir = Path(settings.log_full_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    # 控制台输出
    logger.add(
        sys.stderr,
        level=settings.LOG_LEVEL,
        format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
               "<level>{level: <8}</level> | "
               "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
               "<level>{message}</level>",
        colorize=True,
    )

    # 全量日志文件
    logger.add(
        str(log_dir / "app.log"),
        level="DEBUG",
        rotation=settings.LOG_ROTATION,
        retention=settings.LOG_RETENTION,
        compression="gz",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
               "{name}:{function}:{line} | {message}",
    )

    # 错误日志
    logger.add(
        str(log_dir / "error.log"),
        level="ERROR",
        rotation=settings.LOG_ROTATION,
        retention=settings.LOG_RETENTION,
        compression="gz",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
               "{name}:{function}:{line} | {message}",
    )

    # 交易审计日志（通过 bind(audit=True) 过滤）
    logger.add(
        str(log_dir / "trade.log"),
        level="INFO",
        rotation=settings.LOG_ROTATION,
        retention="90 days",
        filter=lambda record: record["extra"].get("audit") is True,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {message}",
    )

    # 清算报告日志
    logger.add(
        str(log_dir / "settlement.log"),
        level="INFO",
        rotation="1 day",
        retention="365 days",
        filter=lambda record: record["extra"].get("settlement") is True,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {message}",
    )

    logger.info("日志系统初始化完成")


# 审计日志快捷函数
audit_logger = logger.bind(audit=True)
settlement_logger = logger.bind(settlement=True)
