"""统一日志配置：stdout + 滚动文件，并对敏感值脱敏（H-1）。

## 为什么加了文件输出

项目原先只把日志打到 stdout。演示时最小化窗口一关，出错现场就没了；
而排查故障最需要的恰恰是"那一刻到底发生了什么"。

## 为什么必须自己写脱敏

排查问题时最想看的常常是配置，而配置里有 API Key。把 `settings` 中的敏感值
直接塞进 `logging.Filter` 做**字符串替换**，而不是靠"记得别打印"——
靠自觉一定会漏，尤其在 `logger.exception` 打印整个 request 对象时。

## 为什么用替换而不是正则

敏感值是已知的具体字符串（`sk-xxx`、SMTP 密码），直接子串替换最可靠。
正则去猜"什么像密钥"会漏（纯 hex 的 JWT secret 没有特征前缀），也会误伤
（把正常的时间戳、UUID 当密钥打码）。

## 极短值不参与

dev 环境的 `SECRET_KEY` 可能很短，若参与替换，日志里所有含该短串的正常单词都会被
打码，反而看不出问题。因此低于 `_MIN_SECRET_LENGTH` 的值跳过。
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from collections.abc import Iterable
from pathlib import Path

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"

# 脱敏后的占位符：固定字符串便于 grep，也能一眼看出"这里被打码了"
REDACTED = "***REDACTED***"

# 低于这个长度的敏感值不参与替换，避免误伤正常文本
_MIN_SECRET_LENGTH = 8

# 需要脱敏的配置项名（对应 Settings 字段）
_SENSITIVE_FIELDS = (
    "LLM_API_KEY",
    "SECRET_KEY",
    "SMTP_PASSWORD",
    "SEMANTIC_SCHOLAR_API_KEY",
    "MINIO_SECRET_KEY",
    "MINIO_ACCESS_KEY",
    "POSTGRES_PASSWORD",
    # 2026-12-03 加（R8 引入 Redis 密码时必须同步加到这里）：
    # `redis_url` 是 computed_field，连接串里含明文密码，
    # 一旦被 `logger.info(settings)` 或异常回溯带出来就泄了。
    # 加漏这行不会有任何报错 —— 只会安静地把密码写进日志文件。
    "REDIS_PASSWORD",
)


def collect_secrets(settings) -> list[str]:
    """从配置里收集需要脱敏的字面值（已过滤空值与过短值）。"""
    secrets: list[str] = []
    for field in _SENSITIVE_FIELDS:
        value = getattr(settings, field, None)
        if isinstance(value, str):
            text = value.strip()
            if len(text) >= _MIN_SECRET_LENGTH:
                secrets.append(text)
    # 长的先替换：若短串是长串的子串，先替换长串才不会留下残片
    return sorted(set(secrets), key=len, reverse=True)


class RedactFilter(logging.Filter):
    """把日志正文里的敏感字面值替换为占位符。

    同时处理 `record.msg` 与 `record.args`：

    - `logger.info("key=%s", key)` 的密钥在 args 里，只改 msg 抓不到；
    - `logger.info(f"key={key}")` 的密钥已经在 msg 里。
    """

    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        self._secrets = [item for item in secrets if item]

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        record.msg = self._scrub(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._scrub(item) for item in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: self._scrub(value) for key, value in record.args.items()}
        return True

    def _scrub(self, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        return text


def setup_logging(
    level: str = "INFO",
    *,
    settings=None,
    log_dir: Path | None = None,
) -> Path | None:
    """初始化根日志器：stdout + 滚动文件，重复调用不会产生重复 handler。

    返回日志文件路径；目录不可写时返回 None 并退化为仅 stdout——
    日志配置本身不该把服务启不起来。
    """
    formatter = logging.Formatter(_LOG_FORMAT)
    redactor = RedactFilter(collect_secrets(settings)) if settings is not None else None

    root = logging.getLogger()
    # 全量清空：本函数是根日志的独占配置者。只清自己加过的 handler 会与旧版
    # 遗留的 StreamHandler 叠加，导致每条日志打印两遍。
    for handler in list(root.handlers):
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001, S110 - 关闭失败不应影响启动；此处日志系统尚未就绪，写日志会递归
            pass

    root.setLevel(str(level).upper())

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    if redactor is not None:
        stream.addFilter(redactor)
    stream._scia_managed = True  # type: ignore[attr-defined]
    root.addHandler(stream)

    if log_dir is None and settings is not None:
        configured = getattr(settings, "LOG_DIR", "") or ""
        log_dir = Path(configured) if configured else Path(__file__).parents[2] / "logs"

    if log_dir is None:
        return None

    file_path: Path | None = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_path = Path(log_dir) / "scia.log"
        # 按天滚动保留 30 天（2026-11-22 改）：原来按大小 5 MB × 3 份，
        # 排查「昨晚那次故障」时那天的日志往往已经被覆盖掉了 —— 按时间切才能对上
        # 「哪一天出的事」。30 天覆盖常见排查窗口，单文件量级在几 MB，不吃磁盘。
        rotating = logging.handlers.TimedRotatingFileHandler(
            file_path, when="midnight", backupCount=30, encoding="utf-8"
        )
        rotating.setFormatter(formatter)
        if redactor is not None:
            rotating.addFilter(redactor)
        rotating._scia_managed = True  # type: ignore[attr-defined]
        root.addHandler(rotating)
    except OSError:
        logging.getLogger(__name__).warning(
            "日志文件不可写，已退化为仅 stdout：%s", log_dir
        )
        file_path = None

    return file_path
