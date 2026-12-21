"""日志脱敏（H-1）的用例。

最关键的一条：**API Key 不得以任何形式出现在日志里**。
这条测试存在的意义不是覆盖率，而是让"以后有人加了一行打印配置的日志"时能被立刻发现。
"""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.config import Settings
from app.core.logging import REDACTED, RedactFilter, collect_secrets, setup_logging

FAKE_KEY = "sk-test-0123456789abcdef"
FAKE_SECRET = "prod-like-secret-0123456789abcdefghij"


def _settings(**kwargs) -> Settings:
    base = {"ENV": "dev", "LLM_API_KEY": FAKE_KEY, "SECRET_KEY": FAKE_SECRET}
    base.update(kwargs)
    return Settings(**base)


def test_collect_secrets_includes_keys():
    secrets = collect_secrets(_settings())
    assert FAKE_KEY in secrets
    assert FAKE_SECRET in secrets


def test_redis_password_is_redacted():
    """R8 引入 Redis 密码时，必须同步进脱敏名单（2026-12-03）。

    漏掉的后果是**静默的**：不会有任何报错，只是密码安静地写进日志文件。
    而 `redis_url` 是 pydantic 的 computed_field，连接串里含明文密码 ——
    任何一次 `logger.info(settings)` 或异常回溯都会把它带出来。
    """
    redis_pw = "redis-secret-abcdefghijklmnop"
    settings = _settings(REDIS_PASSWORD=redis_pw)
    assert redis_pw in collect_secrets(settings)

    # 连 `redis_url` 整串也要被打码（密码是它的子串）
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname="", lineno=1,
        msg="connect %s", args=(settings.redis_url,), exc_info=None,
    )
    RedactFilter(collect_secrets(settings)).filter(record)
    assert redis_pw not in record.getMessage()
    assert REDACTED in record.getMessage()


def test_short_values_are_not_collected():
    """过短的值不参与替换，否则会把正常单词打码。"""
    settings = _settings(SECRET_KEY="short")
    secrets = collect_secrets(settings)
    assert "short" not in secrets


def test_filter_scrubs_message_body():
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname="", lineno=1,
        msg=f"调用模型 key={FAKE_KEY}", args=(), exc_info=None,
    )
    RedactFilter([FAKE_KEY]).filter(record)
    assert FAKE_KEY not in record.getMessage()
    assert REDACTED in record.getMessage()


def test_filter_scrubs_lazy_args():
    """`logger.info("%s", key)` 的密钥在 args 里，只改 msg 抓不到。"""
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname="", lineno=1,
        msg="key=%s", args=(FAKE_KEY,), exc_info=None,
    )
    RedactFilter([FAKE_KEY]).filter(record)
    assert FAKE_KEY not in record.getMessage()


def test_filter_handles_dict_args():
    record = logging.LogRecord(
        name="t", level=logging.INFO, pathname="", lineno=1,
        msg="key=%(k)s", args=({"k": FAKE_KEY},), exc_info=None,
    )
    RedactFilter([FAKE_KEY]).filter(record)
    assert FAKE_KEY not in record.getMessage()


def test_no_secret_is_written_to_file(tmp_path: Path):
    """端到端：写进日志文件的正文里不得出现原始密钥。"""
    settings = _settings(LOG_DIR=str(tmp_path))
    setup_logging("INFO", settings=settings, log_dir=tmp_path)

    logger = logging.getLogger("scia.test.redact")
    logger.info("配置加载完成，key=%s", FAKE_KEY)
    logger.warning("secret 是 %s", FAKE_SECRET)

    for handler in logging.getLogger().handlers:
        handler.flush()

    log_file = tmp_path / "scia.log"
    assert log_file.exists(), "日志文件未创建"
    content = log_file.read_text(encoding="utf-8")

    assert FAKE_KEY not in content
    assert FAKE_SECRET not in content
    assert REDACTED in content


def test_setup_is_idempotent(tmp_path: Path):
    """重复调用不应产生重复 handler（否则每条日志打印多遍）。"""
    settings = _settings(LOG_DIR=str(tmp_path))
    setup_logging("INFO", settings=settings, log_dir=tmp_path)
    first = len(logging.getLogger().handlers)
    setup_logging("INFO", settings=settings, log_dir=tmp_path)
    second = len(logging.getLogger().handlers)
    assert first == second


def test_unwritable_dir_degrades_to_stdout(tmp_path: Path, monkeypatch):
    """目录不可写时退化为仅 stdout，不能抛异常把服务启不起来。

    用 monkeypatch 强制 mkdir 抛 OSError，而不是依赖某个"在 Windows 上不可写"的路径——
    后者在 Windows 会被当成相对路径照常创建，测试会假通过。
    """
    settings = _settings()

    def boom(*args, **kwargs):
        raise OSError("permission denied (模拟只读文件系统)")

    monkeypatch.setattr(Path, "mkdir", boom)

    result = setup_logging("INFO", settings=settings, log_dir=tmp_path / "logs")
    assert result is None
    assert logging.getLogger().handlers, "应至少保留 stdout handler"


def test_test_runs_do_not_write_production_log_file():
    """跑测试不该往 backend/logs/scia.log 里写（2026-12-21，全面检查 P3-10）。

    `tests/conftest.py` 在导入应用前把 `LOG_DIR` 指到临时目录；这里守住这个约定 ——
    哪天有人删了那行，模拟故障的用例（test_local_scheduler 的「数据库断连」等）
    又会把 ERROR 堆栈灌进生产日志，排查真实故障时会误判。
    """
    from app.core.config import get_settings

    log_dir = str(get_settings().LOG_DIR)
    assert "scia-test-logs-" in log_dir, f"测试期 LOG_DIR 应指向临时目录，实际：{log_dir!r}"
