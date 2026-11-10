"""文件存储适配器的单元测试。

覆盖流式写入与指纹计算、大小限制、目录穿越防护。测试使用 conftest 中注入的临时存储目录。
"""

import hashlib
import io
import uuid
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services import storage

OWNER = uuid.uuid4()


def test_save_stream_writes_file_and_returns_digest() -> None:
    """流式写入应返回可用的存储键、大小与 sha256 指纹。"""
    payload = b"hello scia" * 1000

    stored = storage.save_stream(io.BytesIO(payload), filename="论文 v1.PDF", owner_id=OWNER)

    assert stored.size == len(payload)
    assert stored.sha256 == hashlib.sha256(payload).hexdigest()
    assert stored.name == "论文 v1.PDF"
    # 扩展名统一小写，且键路径包含上传者维度
    assert stored.key.endswith(".pdf")
    assert str(OWNER) in stored.key

    path = storage.resolve(stored.key)
    assert path.is_file()
    assert path.read_bytes() == payload

    storage.delete(stored.key)
    assert not path.exists()


def test_save_stream_enforces_max_bytes_and_cleans_up() -> None:
    """超过大小限制时抛异常，且不留下残留文件。"""
    before = {item.name for item in _storage_files()}

    with pytest.raises(storage.FileTooLargeError):
        storage.save_stream(
            io.BytesIO(b"x" * 1024), filename="big.pdf", owner_id=OWNER, max_bytes=100
        )

    after = {item.name for item in _storage_files()}
    assert after == before


def test_resolve_rejects_path_traversal() -> None:
    """越界文件键必须被拒绝（防目录穿越）。"""
    with pytest.raises(storage.StorageError):
        storage.resolve("../../windows/win.ini")


def test_delete_ignores_missing_file() -> None:
    """删除不存在的文件不应抛异常。"""
    storage.delete("documents/not-exist/whatever.pdf")
    storage.delete(None)


def _storage_files() -> list[Path]:
    root = get_settings().storage_dir_path
    return [path for path in root.rglob("*") if path.is_file()]
