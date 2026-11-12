"""A06（PDF→Word）与 A07（图表提取）的接口测试。

重点验证两件事：
1. 两个接口都不接受客户端传文件路径，只收 document_id
2. A07 的图片 GET 接口能真的返回文件（此前调用了不存在的 storage.open_stream，
   被 except 吞成 404，导致「文件明明在却取不到」）

大模型不涉及；PDF 用 pymupdf 现造，不依赖外部素材。
"""

from __future__ import annotations

import uuid

import pytest

from app.services import storage

EXPORT = "/api/v1/pdf_export/export-word"
EXTRACT = "/api/v1/pdf_images/extract"
IMAGE = "/api/v1/pdf_images"


def _pdf_bytes(text: str = "Laser powder bed fusion process optimisation study.") -> bytes:
    """现造一个含文本层的单页 PDF。"""
    fitz = pytest.importorskip("pymupdf", reason="未安装 pymupdf，跳过 PDF 相关用例")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _attach_pdf(db, document, data: bytes) -> str:
    """把 PDF 存进 storage 并回写 document.file_key，返回存储键。"""
    import io

    stored = storage.save_stream(
        io.BytesIO(data),
        filename="paper.pdf",
        owner_id=document.owner_id,
    )
    document.file_key = stored.key
    db.add(document)
    db.commit()
    db.refresh(document)
    return stored.key


# ---------------- A06：PDF → Word ----------------


def test_export_word_requires_login(client):
    resp = client.post(f"{EXPORT}?document_id={uuid.uuid4()}")
    assert resp.status_code == 401


def test_export_word_without_fulltext_returns_404(client, make_user, bearer, make_document):
    user = make_user(email="e1@imut.edu.cn")
    doc = make_document(owner=user)  # file_key 默认 None

    resp = client.post(f"{EXPORT}?document_id={doc.id}", headers=bearer(user))

    assert resp.status_code == 404
    assert resp.json()["code"] == "FILE_NOT_AVAILABLE"


def test_export_word_others_document_returns_404(client, make_user, bearer, make_document):
    owner = make_user(email="e2@imut.edu.cn")
    other = make_user(email="e3@imut.edu.cn")
    doc = make_document(owner=owner)

    resp = client.post(f"{EXPORT}?document_id={doc.id}", headers=bearer(other))

    assert resp.status_code == 404


def test_export_word_returns_docx(client, db, make_user, bearer, make_document):
    """有原文时能导出 Word，且响应体是真正可打开的 docx（zip 魔数 PK）。"""
    user = make_user(email="e4@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_bytes())

    resp = client.post(f"{EXPORT}?document_id={doc.id}", headers=bearer(user))

    assert resp.status_code == 200
    assert "wordprocessingml" in resp.headers["content-type"]
    assert resp.content[:2] == b"PK", "导出的不是有效 docx（zip 容器）"
    assert len(resp.content) > 1000


# ---------------- A07：图表提取 ----------------


def test_extract_images_requires_login(client):
    resp = client.post(f"{EXTRACT}?document_id={uuid.uuid4()}")
    assert resp.status_code == 401


def test_extract_images_without_fulltext_returns_404(client, make_user, bearer, make_document):
    user = make_user(email="i1@imut.edu.cn")
    doc = make_document(owner=user)

    resp = client.post(f"{EXTRACT}?document_id={doc.id}", headers=bearer(user))

    assert resp.status_code == 404
    assert resp.json()["code"] == "FILE_NOT_AVAILABLE"


def test_get_image_requires_login(client):
    resp = client.get(f"{IMAGE}/pdf-images/x/y.png")
    assert resp.status_code == 401


def test_get_image_rejects_traversal(client, make_user, bearer):
    """带 ../ 的键必须被拒绝，不能读到 storage 之外的文件。"""
    user = make_user(email="i2@imut.edu.cn")

    resp = client.get(f"{IMAGE}/%2E%2E%2F%2E%2E%2Fbackend%2F.env", headers=bearer(user))

    assert resp.status_code in (400, 404), "目录穿越键必须被拒绝"
    # 绝不应返回文件内容
    assert b"LLM_API_KEY" not in resp.content


def test_get_image_missing_file_returns_404(client, make_user, bearer):
    user = make_user(email="i3@imut.edu.cn")

    resp = client.get(f"{IMAGE}/pdf-images/nobody/none.png", headers=bearer(user))

    assert resp.status_code == 404
    assert resp.json()["code"] == "IMAGE_NOT_FOUND"


def test_get_image_returns_file(client, db, make_user, bearer, make_document):
    """核心回归：文件确实存在时，接口必须能返回，而不是 404。

    这条用例针对此前 storage.open_stream 不存在、except 吞掉后
    统一返回 404「图片不存在」的缺陷。
    """
    import io

    user = make_user(email="i4@imut.edu.cn")
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00"
        b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    stored = storage.save_stream(
        io.BytesIO(png), filename="fig.png", owner_id=user.id, prefix="pdf-images"
    )

    resp = client.get(f"{IMAGE}/{stored.key}", headers=bearer(user))

    assert resp.status_code == 200, "文件存在却取不到，说明接口实现有问题"
    assert resp.headers["content-type"].startswith("image/")
    assert resp.content == png
