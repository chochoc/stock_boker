"""
数据库初始化脚本
职责：
1. 创建 SQLite 数据库文件
2. 执行全部 6 张表的建表 SQL + 索引
3. 插入 3 家券商种子数据
"""
from src.utils.logger import setup_logger
from src.config.settings import settings
from src.config.database import db

from loguru import logger


def main() -> None:
    setup_logger()
    logger.info("开始初始化数据库...")

    db.initialize(
        db_path=str(settings.db_full_path),
        wal_mode=settings.DB_WAL_MODE,
        busy_timeout=settings.DB_BUSY_TIMEOUT,
    )
    db.insert_seed_data()

    # 验证
    with db.get_connection() as conn:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        logger.info(f"数据库表列表: {[t['name'] for t in tables]}")

        brokers = conn.execute("SELECT broker_id, broker_name FROM broker_account").fetchall()
        for b in brokers:
            logger.info(f"  券商: {b['broker_name']} ({b['broker_id']})")

    logger.info("数据库初始化完成 ✅")


if __name__ == "__main__":
    main()
