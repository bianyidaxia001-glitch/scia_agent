"""配置与密钥安全的验收用例（对应验收矩阵 A5 / NFR4 的密钥约束）。"""

import pytest

from app.core.config import (
    DEV_SECRET_PLACEHOLDER,
    SECRET_KEY_MIN_BYTES,
    Settings,
)

# 测试用长密钥：长度合规但与任何真实环境无关
LONG_TEST_SECRET = "prod-like-test-secret-0123456789abcdefghijklmnop"


def test_dev_env_allows_placeholder_secret() -> None:
    """dev 环境允许占位密钥，保证本地零配置可跑。"""
    settings = Settings(ENV="dev", SECRET_KEY=DEV_SECRET_PLACEHOLDER)
    settings.validate_runtime()


@pytest.mark.parametrize("env", ["test", "prod"])
def test_non_dev_env_rejects_placeholder_secret(env: str) -> None:
    """非 dev 环境使用占位密钥必须拒绝启动，防止上线误用。"""
    settings = Settings(ENV=env, SECRET_KEY=DEV_SECRET_PLACEHOLDER)
    with pytest.raises(RuntimeError, match="占位符"):
        settings.validate_runtime()


@pytest.mark.parametrize("env", ["test", "prod"])
def test_non_dev_env_rejects_short_secret(env: str) -> None:
    """非 dev 环境密钥过短必须拒绝启动（HMAC-SHA256 签名强度不足）。"""
    settings = Settings(ENV=env, SECRET_KEY="too-short-secret")
    assert len("too-short-secret") < SECRET_KEY_MIN_BYTES
    with pytest.raises(RuntimeError, match="长度不足"):
        settings.validate_runtime()


def test_non_dev_env_accepts_injected_secret() -> None:
    """注入长度合规的密钥后通过自检（用例中不写入任何真实密钥）。"""
    settings = Settings(ENV="prod", SECRET_KEY=LONG_TEST_SECRET)
    settings.validate_runtime()


def test_database_url_is_built_from_parts() -> None:
    """连接串由分项配置拼装，特殊字符需被正确转义。

    显式传入 DATABASE_URL=None，避免受外部环境变量影响（保证用例与运行环境无关）。
    """
    settings = Settings(
        DATABASE_URL=None,
        POSTGRES_HOST="db",
        POSTGRES_PORT=5433,
        POSTGRES_DB="scia",
        POSTGRES_USER="sci user",
        POSTGRES_PASSWORD="p@ss/wd",
    )
    assert settings.database_url == (
        "postgresql+psycopg://sci+user:p%40ss%2Fwd@db:5433/scia"
    )


def test_database_url_override_wins() -> None:
    """显式给出 DATABASE_URL 时，优先于分项配置（CI / 演示场景）。"""
    settings = Settings(DATABASE_URL="sqlite+pysqlite:///:memory:")
    assert settings.database_url == "sqlite+pysqlite:///:memory:"


# ---------------- B-3：检索后端降级路径 ----------------


def test_unimplemented_retrieval_backend_fails_fast_by_default() -> None:
    """默认仍快速失败：不能让"配了 pgvector 实际跑 keyword"静默发生。"""
    settings = Settings(ENV="dev", SECRET_KEY=DEV_SECRET_PLACEHOLDER, RETRIEVAL_BACKEND="pgvector")
    with pytest.raises(RuntimeError, match="尚未实现"):
        settings.validate_runtime()


def test_fallback_flag_allows_startup_but_reports_keyword() -> None:
    """显式开启降级后可启动，但对外披露的后端必须是 keyword。"""
    settings = Settings(
        ENV="dev",
        SECRET_KEY=DEV_SECRET_PLACEHOLDER,
        RETRIEVAL_BACKEND="pgvector",
        RETRIEVAL_BACKEND_FALLBACK_TO_KEYWORD=True,
    )
    settings.validate_runtime()  # 不再抛错

    assert settings.RETRIEVAL_BACKEND == "pgvector"
    assert settings.effective_retrieval_backend == "keyword"


def test_keyword_backend_is_not_marked_degraded() -> None:
    settings = Settings(ENV="dev", SECRET_KEY=DEV_SECRET_PLACEHOLDER)
    assert settings.effective_retrieval_backend == "keyword"
    assert settings.RETRIEVAL_BACKEND == "keyword"
