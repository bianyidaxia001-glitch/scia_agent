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


# ---------------- 图表文件的存储生命週期（清理 / 幂等） ----------------


def _pdf_with_image_bytes() -> bytes:
    """造一个真的嵌入了 PNG 图片的单页 PDF。

    注意：`page.insert_text` 和图���是两件事——只画矩形（矢量）抽不出来，
    必须 `insert_image` 才是内嵌位图，才能被 `get_images` 命中。
    """
    import io

    fitz = pytest.importorskip("pymupdf", reason="未安装 pymupdf，跳过")
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow，跳过")

    buf = io.BytesIO()
    pillow.new("RGB", (60, 40), (180, 205, 240)).save(buf, format="PNG")

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Figure extraction lifecycle test.")
    page.insert_image(fitz.Rect(72, 90, 272, 220), stream=buf.getvalue())
    data = doc.tobytes()
    doc.close()
    return data


def _image_dir(document_id) -> object:
    from app.services.pdf_image_extract import images_prefix

    return storage.resolve(images_prefix(document_id))


def test_extract_writes_under_document_prefix(
    client, db, make_user, bearer, make_document, tmp_path
):
    """图表必须落在 pdf-images/{document_id}/ 下。

    这是「删文献能清干净」的前提：早先按 owner_id 存，
    删文献时根本不知道哪些图属于它。
    """
    from app.services.pdf_image_extract import images_prefix

    user = make_user(email="f1@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_with_image_bytes())

    resp = client.post(f"{EXTRACT}?document_id={doc.id}", headers=bearer(user))

    assert resp.status_code == 200
    images = resp.json()["images"]
    assert len(images) >= 1, "带内嵌位图的 PDF 应该至少抽出一张"
    prefix = images_prefix(doc.id)
    assert all(prefix in path for path in images), f"路径应含 {prefix}：{images}"
    # 磁盘上确实有文件
    assert _image_dir(doc.id).is_dir()


def test_extract_transcodes_jpx_to_png(client, db, make_user, bearer, make_document):
    """JPEG2000（JPX）内嵌图必须转成 PNG 再存。

    实测背景：11.15 那篇中文期刊论文的三张图全是 JPXDecode，
    抽取接口返回 3 张、HTTP 200，但 Chrome / Edge 不支持 JP2，
    页面上是一片空白——「有图」和「能看见图」是两件事。
    """
    import io

    fitz = pytest.importorskip("pymupdf", reason="未安装 pymupdf，跳过")
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow，跳过")

    buf = io.BytesIO()
    pillow.new("RGB", (60, 40), (200, 180, 120)).save(buf, format="JPEG2000")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(fitz.Rect(72, 90, 272, 220), stream=buf.getvalue())
    pdf_bytes = doc.tobytes()
    doc.close()

    user = make_user(email="f-jpx@imut.edu.cn")
    document = make_document(owner=user)
    _attach_pdf(db, document, pdf_bytes)

    resp = client.post(f"{EXTRACT}?document_id={document.id}", headers=bearer(user))
    assert resp.status_code == 200
    images = resp.json()["images"]
    assert len(images) >= 1, "带内嵌 JPX 位图的 PDF 应该至少抽出一张"
    assert all(path.endswith(".png") for path in images), f"JPX 应转成 png：{images}"

    stored = sorted(p for p in _image_dir(document.id).rglob("*") if p.is_file())
    assert stored, "转码后应该有落盘文件"
    for path in stored:
        # Pillow 能打开 = 浏览器基本能显示
        with pillow.open(path) as image:
            assert image.format == "PNG"
            assert image.size == (60, 40)


def test_extract_is_idempotent(client, db, make_user, bearer, make_document):
    """同一篇文献提取两次，磁盘文件数不应翻倍。

    针对此前「每次调用都追加一份、抽 6 次存 6 份」的缺陷。
    """
    user = make_user(email="f2@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_with_image_bytes())

    first = client.post(f"{EXTRACT}?document_id={doc.id}", headers=bearer(user))
    assert first.status_code == 200
    count_after_first = sum(1 for p in _image_dir(doc.id).rglob("*") if p.is_file())

    second = client.post(f"{EXTRACT}?document_id={doc.id}", headers=bearer(user))
    assert second.status_code == 200
    count_after_second = sum(1 for p in _image_dir(doc.id).rglob("*") if p.is_file())

    assert count_after_first == count_after_second, (
        f"重复提取不应堆积文件：第一次 {count_after_first} 个，第二次 {count_after_second} 个"
    )
    assert len(first.json()["images"]) == len(second.json()["images"])


def test_delete_document_clears_extracted_images(
    client, db, make_user, bearer, make_document
):
    """删文献时，它派生的图表必须一起清掉。

    针对此前「只删 storage/documents/ 下的 PDF，pdf-images/ 全部残留」的缺陷。
    """
    user = make_user(email="f3@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_with_image_bytes())

    client.post(f"{EXTRACT}?document_id={doc.id}", headers=bearer(user))
    image_dir = _image_dir(doc.id)
    assert image_dir.is_dir(), "前置条件：图表已生成"

    resp = client.delete(f"/api/v1/library/documents/{doc.id}", headers=bearer(user))
    assert resp.status_code == 204

    assert not image_dir.exists(), "删文献后图表目录应被清理，否则磁盘会无限堆积"


def test_delete_document_without_images_is_fine(
    client, db, make_user, bearer, make_document
):
    """从没提取过图表的文献也能正常删除（目录不存在不该报错）。"""
    user = make_user(email="f4@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_bytes())

    resp = client.delete(f"/api/v1/library/documents/{doc.id}", headers=bearer(user))

    assert resp.status_code == 204


def test_delete_tree_rejects_traversal(tmp_path):
    """`delete_tree` 必须拒绝 ../ 前缀，不能删到存储根目录之外。

    这是新加的函数，唯一危险点就是前缀未经校验就 rglob。
    """
    from app.services import storage as storage_mod

    outside = tmp_path / "keep-me.txt"
    outside.write_text("must survive", encoding="utf-8")

    removed = storage_mod.delete_tree("../" * 6 + "whatever")

    assert removed == 0
    assert outside.exists(), "目录穿越前缀不得删到存储之外"


def test_delete_tree_swallows_system_exit(monkeypatch):
    """清理磁盘失败时不得抛出，只能返回已删数量。

    真实遇到过：开发机的安全删除沙箱在 unlink 时 `raise SystemExit(1)`，
    由于 delete_tree 只接 OSError，异常一路冒到 FastAPI，
    用户看到的是「文献删不掉」，实际数据库记录也没删成。
    磁盘残留是次要问题，主操作必须成功。
    """
    from app.services import storage as storage_mod

    class BoomPath:
        def is_dir(self):
            return True

        def rglob(self, pattern):
            raise SystemExit(1)

    monkeypatch.setattr(storage_mod, "resolve", lambda key: BoomPath())

    removed = storage_mod.delete_tree("pdf-images/anything")

    assert removed == 0, "被拦截时应返回 0，而不是把异常抛给调用方"


def test_delete_document_survives_image_cleanup_failure(
    client, db, make_user, bearer, make_document, monkeypatch
):
    """图表清理失败时，文献本身仍必须删成功。

    这是上一条的接口级验证：用户视角看的是「删除文献」这个动作成不成功。
    """
    from app.services import pdf_image_extract

    user = make_user(email="f5@imut.edu.cn")
    doc = make_document(owner=user)
    _attach_pdf(db, doc, _pdf_bytes())

    def boom(document_id):
        raise SystemExit(1)

    monkeypatch.setattr(pdf_image_extract, "clear_images", boom)
    # library 模块在导入时就绑定了 clear_images，要一并替换
    monkeypatch.setattr("app.services.library.clear_images", boom, raising=False)

    resp = client.delete(f"/api/v1/library/documents/{doc.id}", headers=bearer(user))

    assert resp.status_code == 204, "清理磁盘失败不应让删除文献变成 500"

    from app.models.document import Document

    # 原生 SQL 参数必须用 uuid.hex（无连字符）：sa.Uuid 在 SQLite 里就是这种存储格式。
    # 传 str(uuid)（带连字符）永远查不到 → COUNT 恒为 0 → 断言静默失效
    # （11-13 实测踩过，之前这条是假断言）。expire 掉 identity map 的旧对象再查。
    from sqlalchemy import text as sql_text

    # 先把对象移出 identity map：expire_all 后 session 一动就会尝试重载过期对象，
    # 行已删时抛 ObjectDeletedError，比断言本身更早炸掉。
    # expunge 让 get 真正回库查询，行不在 → 返回 None。
    db.expunge(doc)
    assert db.get(Document, doc.id) is None, "数据库记录必须被删除"
    remaining = db.execute(
        sql_text("SELECT COUNT(*) FROM documents WHERE id = :doc_id"),
        {"doc_id": doc.id.hex},
    ).scalar()
    assert remaining == 0


