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
    except OSError as exc:
        logger.warning("删除文件失败 key=%s error=%s", key, exc)
