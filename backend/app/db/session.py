"""数据库层：引擎、会话、声明式基类。"""

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def _engine_kwargs() -> dict[str, object]:
    """按数据库方言给出引擎参数。

    PostgreSQL/MySQL 使用连接池调优参数；SQLite（单测/离线演示）使用
    SingletonThreadPool，不接受 pool_size/max_overflow，因此必须省略，
    否则导入期 create_engine 会直接抛 TypeError。
    """
    if settings.database_url.startswith("sqlite"):
        return {}
    return {
        "pool_pre_ping": True,
        "pool_size": 10,
        "max_overflow": 20,
        "pool_recycle": 1800,
    }


def enable_sqlite_foreign_keys(target_engine: object) -> bool:
    """让 SQLite 引擎在每个连接上开启外键约束，返回是否已启用。

    背景（这是一个真实踩过的坑）：SQLite 默认 `PRAGMA foreign_keys=OFF`，而且该开关是
    **连接级**的，必须在每个连接建立时执行一次。不开启时，迁移里声明的
    `ON DELETE CASCADE` 只是装饰——删除父行不会级联，直接留下孤儿数据。
    本项目就因此出现过：删文献留下分块、合并文献留下笔记。

    PostgreSQL/MySQL 默认强制外键，无需处理。重复调用不会重复注册监听器。
    """
    if getattr(target_engine, "dialect", None) is None:
        return False
    if target_engine.dialect.name != "sqlite":  # type: ignore[attr-defined]
        return False
    if getattr(target_engine, "_scia_fk_enabled", False):
        return True

    @event.listens_for(target_engine, "connect")
    def _set_sqlite_foreign_keys(dbapi_connection, _connection_record):  # pragma: no cover
        """连接建立即开启外键；游标必须关闭，否则连接池复用时会泄漏。"""
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

    target_engine._scia_fk_enabled = True  # type: ignore[attr-defined]
    return True


# 同步引擎：便于 Celery 任务与 ORM 复用；创建时不建立连接，因此测试环境可安全导入
engine = create_engine(settings.database_url, **_engine_kwargs())
# 必须在任何连接建立前挂上：SQLite 的外键开关是连接级的
enable_sqlite_foreign_keys(engine)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：提供请求级数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database() -> bool:
    """数据库可用性探测，异常时返回 False 而不抛出。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001 - 探针必须吞掉所有异常
        logger.warning("数据库健康检查失败：%s", exc)
        return False
