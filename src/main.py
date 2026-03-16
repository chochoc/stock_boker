"""
QMT 多账户并发交易系统 — 主入口
职责：
1. 加载配置
2. 初始化日志、数据库、风控
3. 连接券商终端
4. 配置定时任务（清算 + 风控日重置）
5. 提供交易命令入口
"""
from __future__ import annotations

import argparse
import signal
import sys
from datetime import datetime

from loguru import logger


def main() -> None:
    """系统主入口"""
    args = parse_args()

    # 1. 加载配置
    from src.config.settings import settings

    # 2. 初始化日志系统
    from src.utils.logger import setup_logger
    setup_logger()
    logger.info(f"🚀 QMT 多账户并发交易系统启动 (env={settings.ENV})")

    # 3. 初始化数据库
    from src.config.database import db
    db.initialize(
        db_path=str(settings.db_full_path),
        wal_mode=settings.DB_WAL_MODE,
    )
    logger.info("📦 数据库初始化完成")

    # 4. 加载券商配置 & 初始化风控
    from src.config.accounts import get_accounts_map
    from src.core.risk_controller import risk_controller

    accounts_map = get_accounts_map()
    risk_controller.initialize(accounts_map)
    logger.info(f"🛡️ 风控初始化完成: {len(accounts_map)} 个账户")

    # 5. 连接券商终端
    from src.core.broker_manager import broker_manager

    connect_results = broker_manager.connect_all()
    connected = [bid for bid, ok in connect_results.items() if ok]
    if not connected:
        logger.error("❌ 没有成功连接的券商，系统无法运行")
        sys.exit(1)

    # 6. 验证连接（首次资金查询）
    from src.core.fund_monitor import fund_monitor
    funds = fund_monitor.query_all_funds()
    if not funds:
        logger.warning("⚠️ 首次资金查询未获取到数据，请检查连接")

    # 7. 配置定时任务
    scheduler = setup_scheduler()

    # 8. 处理命令
    from src.trade_coordinator import trade_coordinator

    if args.command == "trade":
        results = trade_coordinator.execute_trade(
            stock_code=args.stock,
            price=args.price,
            direction=args.direction,
            buy_percentage=args.percentage,
        )
        for r in results:
            print(
                f"  {r.broker_id}: order_id={r.order_id} "
                f"status={r.status_name} "
                f"traded={r.traded_volume}@{r.traded_price:.2f}"
            )
    elif args.command == "cancel":
        trade_coordinator.cancel_all_pending()
        print("已发送全部撤单请求")
    elif args.command == "settle":
        from src.services.settlement_service import settlement_service
        result = settlement_service.run_daily_settlement()
        report = settlement_service.generate_report(result)
        print(report)
    elif args.command == "serve":
        logger.info("📡 进入常驻服务模式，等待定时任务触发…")
        logger.info("    按 Ctrl+C 退出")

        # 注册信号处理
        def shutdown(signum, frame):
            logger.info("收到退出信号，正在关闭…")
            scheduler.shutdown(wait=False)
            broker_manager.disconnect_all()
            db.close()
            logger.info("系统已关闭")
            sys.exit(0)

        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)

        # 保持主线程运行
        try:
            scheduler.start()
            signal.pause()
        except (KeyboardInterrupt, SystemExit):
            shutdown(None, None)
    else:
        # 无命令时显示系统状态
        print(f"环境: {settings.ENV}")
        print(f"已连接券商: {connected}")
        print(f"资金快照: {len(funds)} 个")
        for bid, f in funds.items():
            print(f"  {bid}: 可用=¥{f.cash:,.2f}, 总资产=¥{f.total_asset:,.2f}")
        print("\n使用 --help 查看可用命令")

    # 清理
    if args.command != "serve":
        scheduler.shutdown(wait=False)
        broker_manager.disconnect_all()
        db.close()


def setup_scheduler():
    """配置 APScheduler 定时任务"""
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler()

    # 盘后清算: 15:30 周一到周五
    from src.services.settlement_service import settlement_service
    hour, minute = map(int, settings.SETTLEMENT_TIME.split(":"))
    scheduler.add_job(
        settlement_service.run_daily_settlement,
        trigger="cron",
        hour=hour,
        minute=minute,
        day_of_week="mon-fri",
        misfire_grace_time=3600,
        id="daily_settlement",
    )

    # 风控日重置: 00:00
    from src.core.risk_controller import risk_controller
    scheduler.add_job(
        risk_controller.reset_daily,
        trigger="cron",
        hour=0,
        minute=0,
        id="risk_daily_reset",
    )

    # 数据清理: 03:00 清理 30 天前的 fund_snapshot
    from src.repositories.fund_repository import fund_repository
    scheduler.add_job(
        lambda: fund_repository.cleanup_old(30),
        trigger="cron",
        hour=3,
        minute=0,
        id="fund_snapshot_cleanup",
    )

    logger.info(
        f"⏰ 定时任务配置完成: "
        f"清算={settings.SETTLEMENT_TIME}, 风控重置=00:00, 数据清理=03:00"
    )
    return scheduler


def parse_args() -> argparse.Namespace:
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description="QMT 多账户并发交易系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 查看系统状态
  python -m src.main

  # 买入（每个账户用 10% 可用资金）
  python -m src.main trade --stock 601398.SH --price 5.00 --percentage 0.10

  # 全仓买入
  python -m src.main trade --stock 600519.SH --price 1800.00 --direction BUY

  # 撤销所有进行中的委托
  python -m src.main cancel

  # 手动执行清算
  python -m src.main settle

  # 常驻服务模式
  python -m src.main serve
        """
    )

    subparsers = parser.add_subparsers(dest="command")

    # trade 子命令
    trade_parser = subparsers.add_parser("trade", help="执行交易")
    trade_parser.add_argument("--stock", required=True, help="股票代码 (如 601398.SH)")
    trade_parser.add_argument("--price", type=float, required=True, help="委托价格")
    trade_parser.add_argument("--direction", default="BUY", choices=["BUY", "SELL"],
                              help="交易方向 (默认 BUY)")
    trade_parser.add_argument("--percentage", type=float, default=1.0,
                              help="买入比例 0.0~1.0 (默认 1.0 全仓)")

    # cancel 子命令
    subparsers.add_parser("cancel", help="撤销所有进行中的委托")

    # settle 子命令
    subparsers.add_parser("settle", help="手动执行盘后清算")

    # serve 子命令
    subparsers.add_parser("serve", help="常驻服务模式（等待定时任务）")

    return parser.parse_args()


if __name__ == "__main__":
    main()
