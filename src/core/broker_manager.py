"""
券商账户管理器
职责：
1. 管理 N 个 XtQuantTrader 实例的完整生命周期
2. 每个实例通过 miniQMT 跨进程连接到对应券商的 QMT 客户端
3. 支持动态启停特定券商通道
4. 连接失败时使用指数退避重试
5. 周期性健康检查（每 10 秒）
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from loguru import logger

from src.config.settings import settings
from src.config.accounts import get_accounts_map
from src.models.broker_account import BrokerAccount
from src.models.enums import BrokerStatus

try:
    from xtquant.xttrader import XtQuantTrader
    from xtquant.xttype import StockAccount
except ImportError:
    XtQuantTrader = None  # type: ignore[assignment,misc]
    StockAccount = None   # type: ignore[assignment,misc]


class BrokerManager:
    """
    券商账户管理器 — 管理所有 XtQuantTrader 实例的生命周期
    """

    BACKOFF_SCHEDULE = [5, 10, 30, 60, 120]
    HEALTH_CHECK_INTERVAL = 10  # 秒

    def __init__(self):
        self._traders: dict = {}            # broker_id → XtQuantTrader
        self._accounts: dict = {}           # broker_id → StockAccount
        self._configs: dict[str, BrokerAccount] = {}
        self._callbacks: dict = {}          # broker_id → CallbackHandler
        self._stop_event = threading.Event()
        self._health_thread: threading.Thread | None = None
        self._backoff_counters: dict[str, int] = {}
        self._lock = threading.Lock()

    def connect_all(self) -> dict[str, bool]:
        """连接所有启用的券商终端"""
        accounts_map = get_accounts_map()
        results: dict[str, bool] = {}

        for broker_id, config in accounts_map.items():
            if not config.is_active:
                logger.info(f"⏭️ {config.broker_name} ({broker_id}) 未启用，跳过")
                results[broker_id] = False
                continue
            self._configs[broker_id] = config
            success = self.connect_single(broker_id)
            results[broker_id] = success

        # 启动健康检查线程
        if any(results.values()):
            self._start_health_check()

        connected = [bid for bid, ok in results.items() if ok]
        logger.info(f"券商连接完成: {len(connected)}/{len(results)} 成功 — {connected}")
        return results

    def connect_single(self, broker_id: str) -> bool:
        """连接单个券商终端（带指数退避重试）"""
        config = self._configs.get(broker_id)
        if config is None:
            accounts_map = get_accounts_map()
            config = accounts_map.get(broker_id)
            if config is None:
                logger.error(f"未找到券商配置: {broker_id}")
                return False
            self._configs[broker_id] = config

        # 如果已连接先断开
        if broker_id in self._traders:
            self.disconnect_single(broker_id)

        if XtQuantTrader is None:
            logger.error("xtquant SDK 未安装，无法创建 XtQuantTrader")
            return False

        # 创建回调处理器
        from src.core.callback_handler import CallbackHandler
        callback = CallbackHandler(broker_id)
        self._callbacks[broker_id] = callback

        # 创建交易实例
        trader = XtQuantTrader(config.qmt_path, config.session_id)
        trader.register_callback(callback)
        trader.start()

        # 连接（带指数退避）
        success = self._connect_with_backoff(broker_id, trader, config)
        if not success:
            logger.error(f"❌ {config.broker_name} ({broker_id}) 连接失败，已达最大退避次数")
            return False

        # 创建账户对象并订阅
        account = StockAccount(config.account_id, config.account_type)
        subscribe_result = trader.subscribe(account)
        if subscribe_result != 0:
            logger.warning(f"⚠️ {broker_id} 订阅失败: result={subscribe_result}")

        # 保存实例
        with self._lock:
            self._traders[broker_id] = trader
            self._accounts[broker_id] = account

        # 重置退避计数
        self._backoff_counters[broker_id] = 0

        logger.info(f"✅ {config.broker_name} ({broker_id}) 连接成功, "
                    f"session={config.session_id}")
        return True

    def disconnect_single(self, broker_id: str) -> None:
        """断开单个券商终端"""
        with self._lock:
            trader = self._traders.pop(broker_id, None)
            self._accounts.pop(broker_id, None)
            self._callbacks.pop(broker_id, None)

        if trader is not None:
            try:
                trader.stop()
            except Exception as e:
                logger.warning(f"停止 {broker_id} trader 异常: {e}")

        config = self._configs.get(broker_id)
        name = config.broker_name if config else broker_id
        logger.info(f"🔌 {name} ({broker_id}) 已断开")

    def disconnect_all(self) -> None:
        """断开所有券商终端并停止健康检查"""
        self._stop_event.set()

        broker_ids = list(self._traders.keys())
        for broker_id in broker_ids:
            self.disconnect_single(broker_id)

        if self._health_thread and self._health_thread.is_alive():
            self._health_thread.join(timeout=15)

        logger.info("所有券商连接已断开")

    def get_trader(self, broker_id: str):
        """获取指定券商的交易实例"""
        return self._traders.get(broker_id)

    def get_account(self, broker_id: str):
        """获取指定券商的账号对象"""
        return self._accounts.get(broker_id)

    def get_config(self, broker_id: str) -> BrokerAccount | None:
        """获取指定券商的配置"""
        return self._configs.get(broker_id)

    def get_connected_brokers(self) -> list[str]:
        """获取当前所有已连接的 broker_id 列表"""
        with self._lock:
            return list(self._traders.keys())

    def on_broker_disconnected(self, broker_id: str) -> None:
        """
        由 CallbackHandler.on_disconnected() 调用
        标记断开状态，健康检查线程会自动尝试重连
        """
        with self._lock:
            self._traders.pop(broker_id, None)
            self._accounts.pop(broker_id, None)

        config = self._configs.get(broker_id)
        name = config.broker_name if config else broker_id
        logger.error(f"🔴 {name} ({broker_id}) 连接断开，等待健康检查重连")

        from src.repositories.risk_repository import risk_repository
        from src.models.risk_config import RiskEvent
        risk_repository.insert(RiskEvent(
            broker_id=broker_id,
            trade_date=datetime.now().strftime("%Y-%m-%d"),
            event_type="connection_lost",
            event_detail=f"{name} 连接断开",
            severity="critical",
        ))

    def _connect_with_backoff(self, broker_id: str, trader, config: BrokerAccount) -> bool:
        """带指数退避的连接尝试"""
        backoff_idx = self._backoff_counters.get(broker_id, 0)

        for attempt in range(len(self.BACKOFF_SCHEDULE) + 1):
            try:
                result = trader.connect()
                if result == 0:
                    return True
                logger.warning(f"{broker_id} connect() 返回 {result}")
            except Exception as e:
                logger.warning(f"{broker_id} connect() 异常: {e}")

            idx = min(backoff_idx + attempt, len(self.BACKOFF_SCHEDULE) - 1)
            wait = self.BACKOFF_SCHEDULE[idx]
            logger.info(f"⏳ {broker_id} 重连等待 {wait}s (attempt {attempt + 1})")

            if self._stop_event.wait(timeout=wait):
                return False  # 收到停止信号

        self._backoff_counters[broker_id] = min(
            backoff_idx + 1, len(self.BACKOFF_SCHEDULE) - 1
        )
        return False

    def _start_health_check(self) -> None:
        """启动健康检查线程"""
        if self._health_thread and self._health_thread.is_alive():
            return
        self._stop_event.clear()
        self._health_thread = threading.Thread(
            target=self._health_check_loop,
            name="broker_health_check",
            daemon=True,
        )
        self._health_thread.start()
        logger.info("🏥 健康检查线程已启动")

    def _health_check_loop(self) -> None:
        """健康检查循环（独立线程，每 10 秒执行一次）"""
        while not self._stop_event.is_set():
            if self._stop_event.wait(timeout=self.HEALTH_CHECK_INTERVAL):
                break

            for broker_id, config in list(self._configs.items()):
                if not config.is_active:
                    continue

                trader = self._traders.get(broker_id)
                account = self._accounts.get(broker_id)

                if trader is None or account is None:
                    # 已断开，尝试重连
                    logger.info(f"🔄 {broker_id} 健康检查: 连接丢失，尝试重连")
                    self.connect_single(broker_id)
                    continue

                # 心跳检测：尝试查询资产
                try:
                    asset = trader.query_stock_asset(account)
                    if asset is not None:
                        self._backoff_counters[broker_id] = 0
                    else:
                        logger.warning(f"⚠️ {broker_id} 健康检查: query_stock_asset 返回 None")
                except Exception as e:
                    logger.error(f"❌ {broker_id} 健康检查失败: {e}")
                    self.on_broker_disconnected(broker_id)

        logger.info("🏥 健康检查线程已退出")


# 全局单例
broker_manager = BrokerManager()
