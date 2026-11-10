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


def check_redis() -> bool:
    """Redis 可用性探测，异常时返回 False 而不抛出。"""
    try:
        client = get_redis_client()
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception as exc:  # noqa: BLE001 - 探针必须吞掉所有异常
        logger.warning("Redis 健康检查失败：%s", exc)
        return False
