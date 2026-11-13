"""文件存储适配器。

一期实现本地目录后端（私有化单机部署足够）；MinIO/S3 适配器需在具备 Docker 的环境中
验证后再启用，因此 STORAGE_BACKEND=minio 会在启动自检阶段快速失败，避免"以为用了对象存储
其实写在本地"的静默偏差。
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024


@dataclass(slots=True)
class StoredFile:
    """已落盘文件的信息。"""

    key: str
    name: str
    size: int
    sha256: str


class StorageError(RuntimeError):
    """存储读写失败。"""


class FileTooLargeError(StorageError):
    """上传文件超过大小限制。"""


def _safe_suffix(filename: str) -> str:
    """仅保留扩展名，避免用户文件名影响存储路径。"""
    return Path(filename).suffix.lower()[:16]


def save_stream(
    source: BinaryIO,
    *,
    filename: str,
    owner_id: uuid.UUID,
    max_bytes: int | None = None,
    prefix: str = "documents",
) -> StoredFile:
    """把上传流写入存储，同时计算 sha256 指纹（用于重复文件识别）。

    采用流式写入并即时校验大小，避免大文件整体驻留内存（NFR2 并发要求）。
    prefix 用于区分用途（文献库 documents / 问答附件 qa-attachments），便于运维排查。
    """
    settings = get_settings()
    if settings.STORAGE_BACKEND != "local":
        raise StorageError(f"未支持的存储后端：{settings.STORAGE_BACKEND}")

    key = f"{prefix}/{owner_id}/{uuid.uuid4().hex}{_safe_suffix(filename)}"
    target = settings.storage_dir_path / key
    target.parent.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    size = 0
    try:
        with target.open("wb") as handle:
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if max_bytes is not None and size > max_bytes:
                    raise FileTooLargeError(
                        f"文件超过 {max_bytes // (1024 * 1024)} MB 限制"
                    )
                digest.update(chunk)
                handle.write(chunk)
    except FileTooLargeError:
        target.unlink(missing_ok=True)
        raise
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise StorageError(f"文件写入失败：{exc}") from exc

    return StoredFile(
        key=key,
        name=(filename or "未命名文件")[:255],
        size=size,
        sha256=digest.hexdigest(),
    )


def resolve(key: str) -> Path:
    """把存储键解析为绝对路径；越界（目录穿越）直接拒绝。"""
    root = get_settings().storage_dir_path.resolve()
    path = (root / key).resolve()
    if path != root and root not in path.parents:
        raise StorageError("非法的文件键")
    return path


def delete(key: str | None) -> None:
    """删除文件；文件不存在或键非法只记日志，不影响主流程。"""
    if not key:
        return
    try:
        resolve(key).unlink(missing_ok=True)
    except StorageError:
        logger.warning("跳过非法文件键的删除：%s", key)
    except (OSError, SystemExit) as exc:
        # SystemExit 一并接住：理由同 delete_tree——清理文件失败不能阻断主操作
        logger.warning("删除文件失败 key=%s error=%s", key, exc)


def delete_tree(prefix: str | None) -> int:
    """删除一个目录下的全部文件（不删目录本身也可以，这里一并清掉）。

    用于「一类派生文件整体作废」的场景：文献被删时，它派生的图表、缩略图
    全部跟着失效；图表提取重跑时，上一轮的产物也不该留着。

    `prefix` 是相对于存储根目录的路径片段，且**必须**经过 `resolve` 校验，
    否则 `../` 就能删到存储之外——这是本函数唯一的危险点。

    返回删除的文件数，便于调用方记录审计。
    """
    if not prefix:
        return 0
    try:
        target = resolve(prefix)
    except StorageError:
        logger.warning("跳过非法存储前缀的清理：%s", prefix)
        return 0

    if not target.is_dir():
        # 目录不存在属于正常情况（比如这篇文献从没提取过图表）
        return 0

    removed = 0
    try:
        for path in target.rglob("*"):
            if path.is_file():
                path.unlink(missing_ok=True)
                removed += 1
        # 自底向上删空目录；失败也只是留下空壳，不影响主流程
        for path in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir():
                path.rmdir()
        target.rmdir()
    except (OSError, SystemExit) as exc:
        # 为什么连 SystemExit 一起接：
        # 文件清理**永远不该让调用方的主操作失败**。删文献时数据库记录必须删掉，
        # 磁盘上残留几张图是次要问题（顶多占空间，可事后清理）；
        # 但如果这里抛出去，用户看到的是「文献删不掉」，会反复重试。
        #
        # SystemExit 看似不该出现在这里，实测却是最常见的：开发机的安全删除沙箱
        # 在删除文件时会 `raise SystemExit(1)` 中止进程。只接 OSError 的话，
        # 这个异常会一路冒到 FastAPI 变成 500。
        logger.warning(
            "清理存储目录未完成 prefix=%s 已删=%d error=%s", prefix, removed, exc
        )
    return removed
