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
        """连接建立即开启外键 + WAL；游标必须关闭，否则连接池复用时会泄漏。

        ## 为什么每条连接都要设

        `foreign_keys` 与 `busy_timeout` 是**连接级**的 pragma，必须每连必设。
        `journal_mode` 是**库级且持久**的（写进文件头），设成功一次就一直有效 ——
        但重复执行无副作用，所以放一起最省事。

        ## WAL 解决什么（2026-12-10 验收补）

        默认 `journal_mode=delete` 下，写事务会拿**排他锁**，读事务必须等它结束。
        本项目的异步生成任务（`jobs`）持有写事务的时间可能很长，
        于是前台读请求被阻塞；超过 `busy_timeout` 就抛 `database is locked`，
        表现为「请求卡 5 秒然后 500」。

        WAL 让读不阻塞写、写不阻塞读（单写多读并发），代价是多两个 `-wal` / `-shm`
        文件，以及**不能放在网络文件系统上**（SQLite 官方限制；本项目用本地盘）。

        `busy_timeout` 从 5000 提到 10000：写-写冲突无法靠 WAL 消除，
        只能力气小一点等 —— 但它们比读-写冲突罕见得多。
        """
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            # WAL 是持久设置：这条只在首次（或库还是 delete 模式时）真正改变什么
            cursor.execute("PRAGMA journal_mode=WAL")
            # 写-写冲突的等待上限（毫秒）
            cursor.execute("PRAGMA busy_timeout=10000")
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
