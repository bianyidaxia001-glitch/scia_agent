"""文献库接口的验收用例（FR2.1 上传与元数据抽取、FR2.2 去重/标签/星标/合并、FR2.4 可见性）。"""

import io
import uuid
from pathlib import Path

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.document import Document
from app.models.user import UserRole
from app.services.metadata import MetadataFetchError, PaperMetadata

LIB = "/api/v1/library/documents"
IMPORT = f"{LIB}/import"
UPLOAD = f"{LIB}/upload"

BIBTEX_TWO_ENTRIES = """
@article{a2024, title={激光熔覆层裂纹控制研究}, author={Wang, Wu}, journal={表面技术}, year={2024}}
@inproceedings{b2023, title={Melt pool monitoring in LPBF}, author={Li, Si}, booktitle={ICAM 2023}, year={2023}}
"""


def _manual_payload(**overrides) -> dict:
    """构造一份手工录入请求体。"""
    payload: dict = {
        "source_type": "manual",
        "items": [
            {
                "title": "激光选区熔化工艺参数优化",
                "authors": ["张三", "李四"],
                "year": 2024,
                "venue": "中国激光",
                "doi": "10.3788/CJL2024.0102001",
                "abstract": "研究了激光功率与扫描速度对致密度的影响",
                "keywords": ["增材制造", "工艺参数"],
            }
        ],
        "visibility": "private",
        "tags": ["激光", "增材制造"],
    }
    payload.update(overrides)
    return payload


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


def test_import_manual_creates_document_with_normalized_fields(client, db, make_user, bearer) -> None:
    """手工录入应成功建库，并归一化 DOI 与标签。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        IMPORT,
        headers=bearer(user),
        json=_manual_payload(tags=[" 激光 ", "增材制造", "激光"]),
    )

    assert resp.status_code == 201
    body = resp.json()
    assert len(body["created"]) == 1
    document = body["created"][0]
    assert document["tags"] == ["激光", "增材制造"]
    assert document["doi"] == "10.3788/cjl2024.0102001"
    assert document["source_type"] == "manual"
    assert document["metadata_confidence"] == 1.0
    assert body["duplicates"] == []

    stored = db.scalar(select(Document).where(Document.id == uuid.UUID(document["id"])))
    assert stored is not None
    assert stored.tags_text == "|激光|增材制造|"
    assert stored.title_key == "激光选区熔化工艺参数优化"
    assert stored.dedup_key == "doi:10.3788/cjl2024.0102001"
    assert "document.create" in _actions(db)


def test_import_duplicate_doi_is_skipped_and_reported(client, db, make_user, bearer) -> None:
    """同一上传者重复导入同一 DOI 时自动跳过，并显式回报而非静默丢弃。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    client.post(IMPORT, headers=headers, json=_manual_payload())

    # 标题不同但 DOI 相同 → 仍应判为重复
    second = _manual_payload(items=[{**_manual_payload()["items"][0], "title": "另一个标题"}])
    resp = client.post(IMPORT, headers=headers, json=second)

    assert resp.status_code == 201
    body = resp.json()
    assert body["created"] == []
    assert len(body["duplicates"]) == 1
    assert body["duplicates"][0]["reason"] == "doi"
    assert body["duplicates"][0]["is_owned_by_requester"] is True
    assert "跳过重复" in body["message"]

    assert db.scalar(select(Document).where(Document.owner_id == user.id)) is not None
    assert len(db.scalars(select(Document)).all()) == 1


def test_import_bibtex_batch_creates_multiple_documents(client, db, make_user, bearer) -> None:
    """BibTeX 批量导入应逐条入库。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        IMPORT,
        headers=bearer(user),
        json={"source_type": "bibtex", "value": BIBTEX_TWO_ENTRIES, "tags": ["文献"]},
    )

    assert resp.status_code == 201
    body = resp.json()
    assert len(body["created"]) == 2
    assert {item["source_type"] for item in body["created"]} == {"bibtex"}
    assert all(item["tags"] == ["文献"] for item in body["created"])


def test_import_bibtex_without_entries_returns_422(client, make_user, bearer) -> None:
    """无法解析出条目时给出明确错误，而不是建一条空记录。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        IMPORT, headers=bearer(user), json={"source_type": "bibtex", "value": "这不是 BibTeX"}
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "METADATA_INSUFFICIENT"


def test_import_doi_uses_crossref(
    client, make_user, bearer, monkeypatch
) -> None:
    """DOI 导入应调用 Crossref 官方接口补全元数据。"""
    user = make_user(email="member@imut.edu.cn")

    def fake_fetch(doi: str, **_kwargs) -> PaperMetadata:
        return PaperMetadata(
            title="Additive manufacturing of Ti-6Al-4V",
            authors=["San Zhang"],
            year=2024,
            venue="Additive Manufacturing",
            doi=doi,
            confidence=0.95,
        ).cleaned()

    monkeypatch.setattr("app.api.v1.library.fetch_doi_metadata", fake_fetch)

    resp = client.post(
        IMPORT,
        headers=bearer(user),
        json={"source_type": "doi", "value": "10.1016/J.Addma.2024.104000"},
    )

    assert resp.status_code == 201
    document = resp.json()["created"][0]
    assert document["title"] == "Additive manufacturing of Ti-6Al-4V"
    assert document["doi"] == "10.1016/j.addma.2024.104000"
    assert document["metadata_confidence"] == 0.95
    assert document["source_type"] == "doi"


def test_import_doi_not_found_returns_422(client, make_user, bearer, monkeypatch) -> None:
    """DOI 不存在属于用户可修正问题，返回 422。"""
    user = make_user(email="member@imut.edu.cn")

    def fake_fetch(*_args, **_kwargs):
        raise MetadataFetchError("Crossref 中未找到该 DOI，请核对后重试", kind="not_found")

    monkeypatch.setattr("app.api.v1.library.fetch_doi_metadata", fake_fetch)

    resp = client.post(
        IMPORT, headers=bearer(user), json={"source_type": "doi", "value": "10.9999/nope"}
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "METADATA_FETCH_FAILED"


def test_import_doi_network_error_returns_502(client, make_user, bearer, monkeypatch) -> None:
    """上游/网络异常属于可重试问题，返回 502。"""
    user = make_user(email="member@imut.edu.cn")

    def fake_fetch(*_args, **_kwargs):
        raise MetadataFetchError("调用 Crossref 失败：timeout", kind="network")

    monkeypatch.setattr("app.api.v1.library.fetch_doi_metadata", fake_fetch)

    resp = client.post(
        IMPORT, headers=bearer(user), json={"source_type": "doi", "value": "10.1/x"}
    )

    assert resp.status_code == 502


def test_import_link_with_doi_fills_metadata_via_crossref(
    client, make_user, bearer, monkeypatch
) -> None:
    """含 DOI 的链接应通过官方接口补全标题，并保留 link 来源类型。"""
    user = make_user(email="member@imut.edu.cn")
    monkeypatch.setattr(
        "app.api.v1.library.fetch_doi_metadata",
        lambda doi, **_kwargs: PaperMetadata(title="From Crossref", doi=doi, confidence=0.95),
    )

    resp = client.post(
        IMPORT,
        headers=bearer(user),
        json={"source_type": "link", "value": "https://doi.org/10.1016/j.addma.2024.104000"},
    )

    assert resp.status_code == 201
    document = resp.json()["created"][0]
    assert document["title"] == "From Crossref"
    assert document["source_type"] == "link"


def test_import_link_without_metadata_requires_manual_title(client, make_user, bearer) -> None:
    """无 DOI 的普通链接不抓取页面，要求用户手工补全标题。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        IMPORT,
        headers=bearer(user),
        json={"source_type": "link", "value": "https://example.org/some/blog/post"},
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "METADATA_INSUFFICIENT"
    assert "手工录入" in resp.json()["message"]


def test_import_manual_without_items_returns_422(client, make_user, bearer) -> None:
    """手工录入未提供 items 应被拒绝。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(IMPORT, headers=bearer(user), json={"source_type": "manual"})

    assert resp.status_code == 422


def test_upload_bibtex_file_creates_documents(client, make_user, bearer) -> None:
    """上传 .bib 文件应解析并批量入库。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        UPLOAD,
        headers=bearer(user),
        files={"file": ("refs.bib", BIBTEX_TWO_ENTRIES.encode("utf-8"), "application/x-bibtex")},
        data={"visibility": "team", "tags": "文献库,测试"},
    )

    assert resp.status_code == 201
    body = resp.json()
    assert len(body["created"]) == 2
    assert body["created"][0]["visibility"] == "team"
    assert body["created"][0]["tags"] == ["文献库", "测试"]


def test_upload_rejects_unsupported_file_type(client, make_user, bearer) -> None:
    """非 PDF / BibTeX 文件应返回 415。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        UPLOAD,
        headers=bearer(user),
        files={"file": ("doc.docx", b"PK\x03\x04", "application/msword")},
    )

    assert resp.status_code == 415
    assert resp.json()["code"] == "UNSUPPORTED_FILE_TYPE"


def test_upload_oversized_text_file_returns_413(client, make_user, bearer) -> None:
    """超过大小限制的文本文件应返回 413。"""
    user = make_user(email="member@imut.edu.cn")
    oversized = b"@" + b"x" * (5 * 1024 * 1024 + 10)

    resp = client.post(
        UPLOAD,
        headers=bearer(user),
        files={"file": ("huge.bib", oversized, "application/x-bibtex")},
    )

    assert resp.status_code == 413


def test_upload_blank_pdf_accepted_as_needs_ocr(client, db, make_user, bearer) -> None:
    """无文字层的 PDF（扫描版）**接受**并标记待识别（B3-29，2026-12-08 改）。

    ## 这条测试的语义变过一次，别按旧版理解

    原来是：抽不到元数据 → 删文件 → 422 `METADATA_INSUFFICIENT`。
    但「抽不到元数据」把两类文件混在一起：

      · **无文字层**（扫描版）—— 用户手里就是这篇，他没法换成文字版；
      · **有文字层但认不出标题**（纯公式页、乱码）—— 文件本身有问题。

    现在前者接受（标题用文件名、`needs_ocr=True`），后者仍 422。
    这条用例守前者；后者由下面 `test_upload_pdf_with_text_but_no_title_still_422` 守。

    ## 为什么必须断言「分块 0」

    「接受了」不等于「能检索」。扫描版没有文本可切，分块必然是 0 ——
    如果这里悄悄建了空分块或摘要分块，用户会以为全文已索引，
    搜不到时无从判断是「没识别」还是「识别了但没命中」。
    """
    from pypdf import PdfWriter

    from app.models.document import Document

    user = make_user(email="member@imut.edu.cn")
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)

    resp = client.post(
        UPLOAD,
        headers=bearer(user),
        files={"file": ("我的扫描论文.pdf", buffer.getvalue(), "application/pdf")},
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert len(body["created"]) == 1
    item = body["created"][0]
    # 标题取文件名（去后缀）—— 抽不到元数据时的最有用信息
    assert item["title"] == "我的扫描论文"
    assert item["needs_ocr"] is True
    assert item["ocr_status"] == "pending"
    assert "OCR" in body["message"]

    # `db.get` 要 UUID 对象：SQLite 上 `sa.Uuid` 存 32 位无连字符 hex，
    # 直接传 JSON 里的字符串会走到「属性访问 hex」的分支并抛 AttributeError
    import uuid as uuid_module

    document = db.get(Document, uuid_module.UUID(item["id"]))
    assert document is not None
    assert document.file_key, "文件必须留下，用户还能下载/阅读"
    assert document.needs_ocr is True
    # 没有文本可切 → 0 块。这是如实状态，不是缺陷
    from app.models.chunk import DocumentChunk
    from sqlalchemy import func, select

    chunk_count = db.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
    )
    assert chunk_count == 0


def _pdf_with_text(text: str, *, pages: int = 1) -> bytes:
    """造一份**有文字层**的 PDF（PyMuPDF 可以直接写文本）。"""
    import pymupdf

    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def test_has_text_layer_distinguishes_scan_from_text_pdf(db) -> None:
    """`_has_text_layer` 是 B3-29 分流的唯一判据，单独验它。

    为什么不在接口层测：要构造「有文字层但认不出标题」的 PDF 很难
    （`analyse_pdf_text` 的启发式会从任意一段英文里猜出标题），
    而真正决定流向的就是这一个布尔。把它测准，接口的两个分支各由
    上面那条（扫描版 → 201）和既有用例（无条目 → 422）覆盖。

    判据必须与 `adopt_stored_fulltext` 一致（都是 `MIN_FULLTEXT_CHARS`），
    否则会出现「上传说能 OCR、补挂原文说没文本层」的自相矛盾。
    """
    import tempfile

    from app.api.v1.library import _has_text_layer
    from pypdf import PdfWriter

    # 空白页 → 无文字层
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    blank = io.BytesIO()
    writer.write(blank)

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(blank.getvalue())
        blank_path = handle.name

    # 有文字 → 有文字层（字数要过 200，见 MIN_FULLTEXT_CHARS）
    long_text = "Laser powder bed fusion residual stress measurement " * 20
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as handle:
        handle.write(_pdf_with_text(long_text, pages=3))
        text_path = handle.name

    try:
        assert _has_text_layer(Path(blank_path)) is False
        assert _has_text_layer(Path(text_path)) is True
    finally:
        Path(blank_path).unlink(missing_ok=True)
        Path(text_path).unlink(missing_ok=True)


def test_duplicate_pdf_file_is_detected_by_file_hash(client, db, make_user, bearer, monkeypatch) -> None:
    """同一用户重复上传同一 PDF 时，按文件指纹判重并跳过。"""
    from app.services.metadata import PaperMetadata as Meta

    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="同一个 PDF 的标题", year=2024, confidence=0.5),
    )

    pdf_bytes = b"%PDF-1.4 fake content for hash test"
    first = client.post(UPLOAD, headers=headers, files={"file": ("a.pdf", pdf_bytes, "application/pdf")})
    second = client.post(UPLOAD, headers=headers, files={"file": ("b.pdf", pdf_bytes, "application/pdf")})

    assert first.status_code == 201
    assert len(first.json()["created"]) == 1
    assert second.status_code == 201
    assert second.json()["created"] == []
    assert second.json()["duplicates"][0]["reason"] == "file_hash"
    assert len(db.scalars(select(Document)).all()) == 1


def test_list_filters_by_query_tag_starred_and_year(client, make_user, bearer) -> None:
    """列表应支持关键词、标签、星标与年份筛选。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)

    client.post(IMPORT, headers=headers, json=_manual_payload(tags=["激光"]))
    client.post(
        IMPORT,
        headers=headers,
        json=_manual_payload(
            items=[
                {
                    "title": "电弧增材制造综述",
                    "authors": ["王五"],
                    "year": 2022,
                    "doi": "10.1/waam",
                }
            ],
            tags=["电弧"],
        ),
    )

    assert client.get(LIB, headers=headers).json()["total"] == 2
    assert client.get(f"{LIB}?tag=激光", headers=headers).json()["total"] == 1
    assert client.get(f"{LIB}?q=激光", headers=headers).json()["total"] == 1
    assert client.get(f"{LIB}?q=电弧", headers=headers).json()["total"] == 1
    assert client.get(f"{LIB}?q=不存在的关键词", headers=headers).json()["total"] == 0
    assert client.get(f"{LIB}?year=2022", headers=headers).json()["total"] == 1
    assert client.get(f"{LIB}?starred=true", headers=headers).json()["total"] == 0


def test_private_document_is_invisible_to_other_member(client, db, make_user, bearer) -> None:
    """私有文献对其他会员不可见：列表不出现、详情按 404 处理。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")

    created = client.post(IMPORT, headers=bearer(owner), json=_manual_payload()).json()["created"][0]

    listing = client.get(LIB, headers=bearer(other)).json()
    assert listing["total"] == 0

    detail = client.get(f"{LIB}/{created['id']}", headers=bearer(other))
    assert detail.status_code == 404
    assert detail.json()["code"] == "DOCUMENT_NOT_FOUND"


def test_team_and_public_visibility_rules(client, make_user, bearer) -> None:
    """团队可见：会员可见、访客不可见；公开：访客亦可见。"""
    owner = make_user(email="owner@imut.edu.cn")
    member = make_user(email="member2@imut.edu.cn", username="member2")
    guest = make_user(email="guest@imut.edu.cn", username="guest", role=UserRole.guest)

    client.post(IMPORT, headers=bearer(owner), json=_manual_payload(visibility="team"))
    client.post(
        IMPORT,
        headers=bearer(owner),
        json=_manual_payload(
            visibility="public",
            items=[{**_manual_payload()["items"][0], "title": "公开文献", "doi": "10.1/open"}],
        ),
    )

    assert client.get(LIB, headers=bearer(member)).json()["total"] == 2
    guest_listing = client.get(LIB, headers=bearer(guest)).json()
    assert guest_listing["total"] == 1
    assert guest_listing["items"][0]["title"] == "公开文献"


def test_update_tags_and_star_then_filter(client, make_user, bearer) -> None:
    """编辑标签与星标后，列表筛选应立即生效。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    created = client.post(IMPORT, headers=headers, json=_manual_payload(tags=["激光"])).json()[
        "created"
    ][0]

    resp = client.patch(
        f"{LIB}/{created['id']}",
        headers=headers,
        json={"tags": ["重点", "激光"], "is_starred": True, "abstract": "修订后的摘要"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["tags"] == ["重点", "激光"]
    assert body["is_starred"] is True
    assert body["abstract"] == "修订后的摘要"

    assert client.get(f"{LIB}?tag=重点", headers=headers).json()["total"] == 1
    starred = client.get(f"{LIB}?starred=true", headers=headers).json()
    assert starred["total"] == 1
    assert starred["items"][0]["id"] == created["id"]


def test_update_title_recomputes_dedup_key(client, db, make_user, bearer) -> None:
    """修改标题/DOI 后必须重算去重键，否则后续去重会失效。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    created = client.post(
        IMPORT,
        headers=headers,
        json=_manual_payload(items=[{"title": "初始标题", "doi": None}]),
    ).json()["created"][0]

    client.patch(f"{LIB}/{created['id']}", headers=headers, json={"doi": "10.1/NewDoi"})

    stored = db.scalar(select(Document).where(Document.id == uuid.UUID(created["id"])))
    assert stored.dedup_key == "doi:10.1/newdoi"


def test_manual_metadata_edit_clears_review_flag(client, db, make_user, bearer) -> None:
    """人工改过关键元数据后，置信度置 1.0，列表不再提示「待人工复核」。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

    stored = db.scalar(select(Document).where(Document.id == uuid.UUID(created["id"])))
    stored.metadata_confidence = 0.5
    db.commit()

    before = client.get(LIB, headers=headers).json()["items"][0]
    assert before["metadata_confidence"] == 0.5

    resp = client.patch(
        f"{LIB}/{created['id']}",
        headers=headers,
        json={"title": "人工核对后的标题", "venue": "中国激光"},
    )

    assert resp.status_code == 200
    assert resp.json()["metadata_confidence"] == 1.0
    after = client.get(LIB, headers=headers).json()["items"][0]
    assert after["metadata_confidence"] == 1.0


def test_tag_only_edit_keeps_low_confidence(client, db, make_user, bearer) -> None:
    """只改标签/星标不算复核，低置信度必须保留，否则提示会被误清掉。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

    stored = db.scalar(select(Document).where(Document.id == uuid.UUID(created["id"])))
    stored.metadata_confidence = 0.5
    db.commit()

    resp = client.patch(
        f"{LIB}/{created['id']}",
        headers=headers,
        json={"tags": ["另加一标签"], "is_starred": True},
    )

    assert resp.status_code == 200
    assert resp.json()["metadata_confidence"] == 0.5


def test_update_by_other_user_returns_403(client, make_user, bearer) -> None:
    """他人不可修改自己的文献。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    created = client.post(IMPORT, headers=bearer(owner), json=_manual_payload(visibility="public"))
    document_id = created.json()["created"][0]["id"]

    resp = client.patch(
        f"{LIB}/{document_id}", headers=bearer(other), json={"is_starred": True}
    )

    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"


def test_merge_duplicates_unions_tags_and_deletes_source(client, db, make_user, bearer) -> None:
    """手动合并：目标保留主体、标签取并集、来源被删除、审计留痕。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)

    # 同标题但一条有 DOI、一条无 DOI → 去重键不同，可共存，需要手动合并
    first = client.post(
        IMPORT, headers=headers, json=_manual_payload(tags=["激光"])
    ).json()["created"][0]
    second = client.post(
        IMPORT,
        headers=headers,
        json=_manual_payload(
            tags=["重复"],
            items=[
                {
                    "title": "激光选区熔化工艺参数优化",
                    "authors": [],
                    "year": None,
                    "doi": None,
                    "venue": "来源期刊",
                    "abstract": "来源摘要",
                    "url": "https://example.org/source-paper",
                }
            ],
        ),
    ).json()["created"][0]
    assert first["id"] != second["id"]

    resp = client.post(
        f"{LIB}/{first['id']}/merge", headers=headers, json={"source_ids": [second["id"]]}
    )

    assert resp.status_code == 200
    target = resp.json()["target"]
    assert set(target["tags"]) == {"激光", "重复"}
    # 目标已有字段不被来源覆盖（合并只补全缺失字段）
    assert target["abstract"] == "研究了激光功率与扫描速度对致密度的影响"
    assert target["venue"] == "中国激光"
    # 目标缺失的链接由来源补全
    assert target["url"] == "https://example.org/source-paper"
    assert resp.json()["merged_ids"] == [second["id"]]

    # 来源已被删除
    assert client.get(f"{LIB}/{second['id']}", headers=headers).status_code == 404
    assert len(db.scalars(select(Document)).all()) == 1
    assert "document.merge" in _actions(db)


def test_merge_other_users_document_is_denied_and_audited(client, db, make_user, bearer) -> None:
    """不能把他人文献合并进自己的条目，且越权尝试要留痕。"""
    owner = make_user(email="owner@imut.edu.cn")
    attacker = make_user(email="attacker@imut.edu.cn", username="attacker")

    victim = client.post(
        IMPORT, headers=bearer(owner), json=_manual_payload(visibility="team")
    ).json()["created"][0]
    mine = client.post(IMPORT, headers=bearer(attacker), json=_manual_payload()).json()["created"][0]

    resp = client.post(
        f"{LIB}/{mine['id']}/merge",
        headers=bearer(attacker),
        json={"source_ids": [victim["id"]]},
    )

    assert resp.status_code == 403
    db.expire_all()
    denied = db.scalars(select(AuditLog).where(AuditLog.action == "permission.denied")).all()
    assert len(denied) == 1
    assert denied[0].target_id == victim["id"]


def test_delete_document_removes_record(client, db, make_user, bearer) -> None:
    """删除文献应移除记录并留痕。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

    resp = client.delete(f"{LIB}/{created['id']}", headers=headers)

    assert resp.status_code == 204
    assert client.get(f"{LIB}/{created['id']}", headers=headers).status_code == 404
    assert db.scalars(select(Document)).all() == []
    assert "document.delete" in _actions(db)


def test_deleted_document_file_is_removed_from_disk(client, db, make_user, bearer, monkeypatch) -> None:
    """上传型文献被删除后，磁盘上的原文文件也应被清理（不留下孤儿文件）。"""
    from app.services import storage
    from app.services.metadata import PaperMetadata as Meta

    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="待删除的 PDF", year=2024, confidence=0.5),
    )

    created = client.post(
        UPLOAD,
        headers=headers,
        files={"file": ("to-delete.pdf", b"%PDF-1.4 to be deleted", "application/pdf")},
    ).json()["created"][0]
    assert created["file_name"] == "to-delete.pdf"

    document = db.scalar(select(Document).where(Document.id == uuid.UUID(created["id"])))
    assert document is not None and document.file_key is not None
    file_path = storage.resolve(document.file_key)
    assert file_path.is_file()

    assert client.delete(f"{LIB}/{created['id']}", headers=headers).status_code == 204
    assert not file_path.exists()


def test_manual_import_builds_chunks_immediately(
    client, make_user, bearer, db
) -> None:
    """手工导入后应立刻有分块，否则这篇文献在检索里彻底不存在。

    该缺口曾长期存在：导入只写文献行，分块要等到批量脚本或人工「重建索引」。
    对用户的表现是「导入成功、提问时怎么都检索不到」。
    """
    from app.models.chunk import DocumentChunk

    user = make_user()
    resp = client.post(
        "/api/v1/library/documents/import",
        json={
            "source_type": "manual",
            "items": [
                {
                    "title": "超声振动辅助对激光熔覆致密度的影响",
                    "abstract": "超声振动可细化晶粒。\n\n振幅过大时引入气孔，致密度下降。",
                }
            ],
        },
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text[:200]
    document_id = uuid.UUID(resp.json()["created"][0]["id"])

    chunks = db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).count()
    print("导入后分块数:", chunks)
    assert chunks > 0, "导入未建分块：该文献无法被检索到"


# --- A01：原文文件读取接口（供阅读器内嵌显示） ---


def test_get_document_file_returns_pdf_inline(client, db, make_user, bearer, monkeypatch) -> None:
    """正常路径：上传的 PDF 能按文件流取回，且是 inline 而非 attachment。"""
    from app.services.metadata import PaperMetadata as Meta

    user = make_user(email="reader@imut.edu.cn")
    headers = bearer(user)
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="可读的 PDF", year=2024, confidence=0.5),
    )

    created = client.post(
        UPLOAD,
        headers=headers,
        files={"file": ("paper.pdf", b"%PDF-1.4 hello reader", "application/pdf")},
    ).json()["created"][0]

    resp = client.get(f"{LIB}/{created['id']}/file", headers=headers)
    assert resp.status_code == 200
    assert resp.content == b"%PDF-1.4 hello reader"
    assert resp.headers["content-type"].startswith("application/pdf")
    assert resp.headers["content-disposition"].startswith("inline;")


def test_get_document_file_uses_rfc5987_for_non_ascii_name(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """中文文件名必须做 RFC 5987 编码，否则部分浏览器下会乱码。"""
    from app.services.metadata import PaperMetadata as Meta

    user = make_user(email="reader@imut.edu.cn")
    headers = bearer(user)
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="中文名字的 PDF", year=2024, confidence=0.5),
    )

    created = client.post(
        UPLOAD,
        headers=headers,
        files={"file": ("激光熔覆研究.pdf", b"%PDF-1.4 cn", "application/pdf")},
    ).json()["created"][0]

    resp = client.get(f"{LIB}/{created['id']}/file", headers=headers)
    assert resp.status_code == 200
    disposition = resp.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    # 原始中文不应直接出现在响应头里（HTTP 头必须为 ASCII）
    assert "激光熔覆研究" not in disposition


def test_get_document_file_without_fulltext_returns_file_not_available(
    client, make_user, bearer
) -> None:
    """只有题录、没挂原文的文献要给出专门的错误码，前端据此显示「上传原文」引导。"""
    user = make_user(email="reader@imut.edu.cn")
    headers = bearer(user)

    created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

    resp = client.get(f"{LIB}/{created['id']}/file", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "FILE_NOT_AVAILABLE"


def test_get_document_file_of_invisible_document_returns_404(client, make_user, bearer) -> None:
    """他人的私有文献按不存在处理（404，不泄露存在性）。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")

    created = client.post(
        IMPORT, headers=bearer(owner), json=_manual_payload(visibility="private")
    ).json()["created"][0]

    resp = client.get(f"{LIB}/{created['id']}/file", headers=bearer(other))
    assert resp.status_code == 404
    assert resp.json()["code"] == "DOCUMENT_NOT_FOUND"


def test_get_document_file_missing_on_disk_returns_file_missing(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """记录里有 file_key 但磁盘文件没了，要与「未上传」区分开，否则用户查不出原因。"""
    from app.services import storage
    from app.services.metadata import PaperMetadata as Meta

    user = make_user(email="reader@imut.edu.cn")
    headers = bearer(user)
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="会丢失的 PDF", year=2024, confidence=0.5),
    )

    created = client.post(
        UPLOAD,
        headers=headers,
        files={"file": ("lost.pdf", b"%PDF-1.4 lost", "application/pdf")},
    ).json()["created"][0]

    document = db.scalar(select(Document).where(Document.id == uuid.UUID(created["id"])))
    assert document is not None and document.file_key is not None
    storage.resolve(document.file_key).unlink()

    resp = client.get(f"{LIB}/{created['id']}/file", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "FILE_MISSING"


# ---------------- ids 过滤（B3-25）----------------
#
# 「查这批文献」从引用网络带一批 id 过来只显示这批。
# 三条要守：按 id 精确筛、非法 id 不让它退化成全库、越权 id 不返回。


def test_ids_filter_returns_only_those(client, db, make_user, bearer, make_document):
    user = make_user(email="b325-ids-a@imut.edu.cn")
    first = make_document(owner=user, title="第一篇")
    second = make_document(owner=user, title="第二篇")
    make_document(owner=user, title="第三篇")

    resp = client.get(
        f"/api/v1/library/documents?ids={first.id},{second.id}", headers=bearer(user)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert {item["title"] for item in body["items"]} == {"第一篇", "第二篇"}


def test_ids_ignores_invalid_entries(client, db, make_user, bearer, make_document):
    """非法项忽略，剩下的照常筛 —— 中间有一篇被删了不该整页报错。"""
    user = make_user(email="b325-ids-b@imut.edu.cn")
    doc = make_document(owner=user, title="有效的那篇")

    resp = client.get(
        f"/api/v1/library/documents?ids={doc.id},not-a-uuid,,", headers=bearer(user)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 1


def test_ids_all_invalid_returns_empty_not_everything(client, db, make_user, bearer, make_document):
    """**全非法时必须回空**，不能退化成「不过滤」。

    退化的后果最糟：用户以为在看「这批」，实际看到的是全库，
    而界面上没有任何迹象说明筛选没生效。
    """
    user = make_user(email="b325-ids-c@imut.edu.cn")
    make_document(owner=user, title="库里有这篇")

    resp = client.get("/api/v1/library/documents?ids=foo,bar", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] == 0
    assert resp.json()["items"] == []


def test_ids_does_not_leak_others_documents(client, db, make_user, bearer, make_document):
    owner = make_user(email="b325-ids-d1@imut.edu.cn")
    other = make_user(email="b325-ids-d2@imut.edu.cn")
    mine = make_document(owner=other, title="我能看见的")
    theirs = make_document(owner=owner, title="别人的私有")

    resp = client.get(
        f"/api/v1/library/documents?ids={mine.id},{theirs.id}", headers=bearer(other)
    )
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["title"] == "我能看见的"


def test_ids_dedupes_repeated(client, db, make_user, bearer, make_document):
    """同一个 id 传两遍不该让 total 翻倍。"""
    user = make_user(email="b325-ids-e@imut.edu.cn")
    doc = make_document(owner=user, title="只传一次就够")

    resp = client.get(
        f"/api/v1/library/documents?ids={doc.id},{doc.id}", headers=bearer(user)
    )
    assert resp.json()["total"] == 1
