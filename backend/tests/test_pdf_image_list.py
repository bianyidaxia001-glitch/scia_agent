"""配图列表端点测试（B5 的前置能力）。

## 为什么需要这个端点（而不是前端直接拼路径）

原来只有「抽取」和「取文件」两个端点，中间缺一步：用户抽完图，
下次打开页面无从知道有哪些图可看 —— 只能重新抽一遍（重复写盘）。
图片理解要有「选一张图来提问」的入口，就必须能列出。

## 守什么

1. **只列自己的图**。图片路径含 owner_id，跨用户扫会泄露
   「谁抽过哪些图」，而且别人的抽图结果对他也没意义。
2. **没有原文的文献返回空列表，不是 404**。前端要能区分
   「文献不存在」（404）与「这篇还没抽过图」（空列表），
   前者该报错、后者该引导去抽图。
3. **不存在的文件不出现在结果里**。目录里可能有别的残留文件
   （比如用户手动拷进来的 .txt），只列 .png。
"""

from __future__ import annotations

import uuid

import pytest

from app.core.config import get_settings

LIST = "/api/v1/pdf_images/list/{document_id}"


@pytest.fixture()
def storage_root(tmp_path, monkeypatch):
    """把 storage 根指到临时目录，避免碰到仓库里的真实图片。"""
    monkeypatch.setattr(
        type(get_settings()), "storage_dir_path", property(lambda self: tmp_path)
    )
    return tmp_path


def _png() -> bytes:
    """最小合法 PNG（1×1 透明）。"""
    import base64

    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
        "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )


def _place_image(root, *, document_id: uuid.UUID, owner_id: uuid.UUID, name: str) -> str:
    folder = root / "pdf-images" / str(document_id) / str(owner_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(_png())
    return f"pdf-images/{document_id}/{owner_id}/{name}"


def test_lists_own_images(client, bearer, make_user, make_document, storage_root):
    """正常路径：列出自己抽过的图，key 能直接拿去取文件。"""
    owner = make_user(email="v1@x.edu.cn")
    document = make_document(owner=owner)
    _place_image(storage_root, document_id=document.id, owner_id=owner.id, name="a.png")
    _place_image(storage_root, document_id=document.id, owner_id=owner.id, name="b.png")

    resp = client.get(LIST.format(document_id=document.id), headers=bearer(owner))
    assert resp.status_code == 200
    images = resp.json()["images"]
    assert len(images) == 2
    assert {item["name"] for item in images} == {"a", "b"}
    # key 必须是相对 storage 根的完整路径（前端要拼 /pdf_images/{key}）
    for item in images:
        assert item["key"].startswith(f"pdf-images/{document.id}/{owner.id}/")
        assert item["key"].endswith(".png")
        assert item["size"] > 0


def test_empty_when_nothing_extracted(client, bearer, make_user, make_document, storage_root):
    """没抽过图 → 空列表，不是 404。

    前端据此显示「去抽图」的引导，而不是报错。
    """
    owner = make_user(email="v2@x.edu.cn")
    document = make_document(owner=owner)
    assert storage_root  # 用掉 fixture，确保 storage 已隔离

    resp = client.get(LIST.format(document_id=document.id), headers=bearer(owner))
    assert resp.status_code == 200
    assert resp.json()["images"] == []


def test_does_not_list_other_users_images(
    client, bearer, make_user, make_document, storage_root
):
    """只列自己的图。

    同一篇文献被两个人抽过（team 可见场景），各人只看自己的目录 ——
    既因为别人的抽图结果对他没意义，也避免泄露「谁抽过哪些图」。
    """
    owner = make_user(email="v3@x.edu.cn")
    other = make_user(email="v4@x.edu.cn")
    document = make_document(owner=owner, visibility="team")

    _place_image(storage_root, document_id=document.id, owner_id=owner.id, name="mine.png")
    _place_image(storage_root, document_id=document.id, owner_id=other.id, name="theirs.png")

    resp = client.get(LIST.format(document_id=document.id), headers=bearer(owner))
    names = {item["name"] for item in resp.json()["images"]}
    assert names == {"mine"}, f"看到了别人的图：{names}"


def test_ignores_non_png_files(client, bearer, make_user, make_document, storage_root):
    """目录里的非 .png 文件不列出来。

    用户可能手动往目录里塞过东西，列出来会让前端拿到打不开的 key。
    """
    owner = make_user(email="v5@x.edu.cn")
    document = make_document(owner=owner)
    folder = storage_root / "pdf-images" / str(document.id) / str(owner.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "good.png").write_bytes(_png())
    (folder / "junk.txt").write_text("not an image", encoding="utf-8")
    (folder / "junk.jpg").write_bytes(b"fake")

    resp = client.get(LIST.format(document_id=document.id), headers=bearer(owner))
    assert [item["name"] for item in resp.json()["images"]] == ["good"]


def test_missing_document_returns_404(client, bearer, make_user, storage_root):
    """文献不存在时 404 —— 与「没抽过图」的空列表区分开。"""
    owner = make_user(email="v6@x.edu.cn")
    assert storage_root
    resp = client.get(LIST.format(document_id=uuid.uuid4()), headers=bearer(owner))
    assert resp.status_code == 404


def test_invisible_document_returns_404(
    client, bearer, make_user, make_document, storage_root
):
    """别人的私有文献 → 404（与不可见口径一致，不泄露存在性）。"""
    owner = make_user(email="v7@x.edu.cn")
    outsider = make_user(email="v8@x.edu.cn")
    document = make_document(owner=owner, visibility="private")
    assert storage_root

    resp = client.get(LIST.format(document_id=document.id), headers=bearer(outsider))
    assert resp.status_code == 404


def test_requires_login(client, make_user, make_document, storage_root):
    """未登录不能列图。"""
    owner = make_user(email="v9@x.edu.cn")
    document = make_document(owner=owner)
    assert storage_root
    resp = client.get(LIST.format(document_id=document.id))
    assert resp.status_code == 401
