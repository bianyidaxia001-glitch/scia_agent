"""Redis 连接与健康检查。"""

import logging

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def get_redis_client() -> redis.Redis:
    """创建 Redis 客户端（短超时，避免探针阻塞）。"""
    settings = get_settings()
    return redis.from_url(
        settings.redis_url,
        socket_connect_timeout=1,
        socket_timeout=1,
        decode_responses=True,
    )


def redis_enabled() -> bool:
    """是否启用了 Redis（显式开关，默认关）。

    不能用「REDIS_HOST 为空」判断 —— 它有默认值 127.0.0.1，永远非空。
    """
    try:
        return bool(get_settings().REDIS_ENABLED)
    except Exception:  # noqa: BLE001 - 配置读不出来按未启用处理，不影响探针
        return False


def check_redis() -> bool:
    """Redis 可用性探测。

    未启用时返回 True（视为「不适用」而非「不健康」）—— 否则演示环境会永远
    degraded，健康检查就失去了「看到 200 就正常」的意义。
    启用但连不上仍返回 False，生产语义不变。
    """
    if not redis_enabled():
        return True
    try:
        client = get_redis_client()
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001 - 探针必须吞掉所有异常
        logger.warning("Redis 健康检查失败：%s", exc)
        return False
