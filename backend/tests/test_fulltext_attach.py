"""原文补挂用例（数据侧：把用户手里的原文 PDF 接入全文检索）。

覆盖点：
- 元数据文献补挂原文后，分块来源由 `metadata` 变为 `pdf`，全文**当场可被检索**；
- 重复补挂会替换旧文件（`replaced=True`）且旧文件被清理；
- 只接受 PDF（其它类型 415）；扫描版/无文本层 PDF 422，且**不改动文献任何状态**、不留残留文件；
- 越权：他人文献 403、不可见文献 404（不泄露存在性）；
- 审计留痕：成功与失败都写 `document.fulltext.attach`。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.audit import AuditLog
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.services import chunking, rag, storage

LIB = "/api/v1/library/documents"

FULLTEXT = (
    "Laser powder bed fusion of Ti-6Al-4V was investigated in this study. "
    "Increasing the scan speed from 800 mm/s to 1200 mm/s reduced the relative density "
    "from 99.5 percent to 98.1 percent and promoted balling defects on the top surface. "
    "Porosity measured by Archimedes method increased from 0.5 percent to 1.9 percent. "
    "A volumetric energy density of 55 J per cubic millimetre produced fully dense samples."
)


def _pdf_with_text(text: str) -> bytes:
    """生成含文本层的 PDF（用于验证全文抽取与分块）。

    说明：pypdf 只提供内部 API 用于写入内容流，故这里用 `_add_object`；
    若某个版本的 pypdf 不再提供该能力，用例会显式跳过而不是静默通过。
    """
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    if not hasattr(writer, "_add_object"):
        pytest.skip("当前 pypdf 版本不提供 _add_object，无法生成含文本层的 PDF")

    page = writer.add_blank_page(width=400, height=400)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    escaped = text.replace("(", "\\(").replace(")", "\\)")
    stream.set_data(("BT /F1 10 Tf 20 340 Td (" + escaped + ") Tj ET").encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)

    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _blank_pdf() -> bytes:
    """无文本层的 PDF（模拟扫描版）。"""
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _stored_file_count() -> int:
    root = get_settings().storage_dir_path
    return sum(1 for path in root.rglob("*") if path.is_file()) if root.exists() else 0


def _chunk_sources(db, document_id) -> set[str]:
    return set(
        db.scalars(
            select(DocumentChunk.source).where(DocumentChunk.document_id == document_id)
        ).all()
    )


def test_attach_fulltext_makes_full_text_searchable(client, db, make_user, bearer, make_document):
    """补挂原文后：分块来源变为 pdf，且全文内容**当场可被检索到**。"""
    owner = make_user()
    headers = bearer(owner)
    document = make_document(
        owner=owner,
        title="Scan speed and porosity in LPBF",
        abstract="摘要：仅含题录与摘要的元数据文献。",
    )
    chunking.build_chunks(db, document)
    assert _chunk_sources(db, document.id) == {"metadata"}

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=headers,
        files={"file": ("原文.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["chunks"] > 0
    assert body["replaced"] is False
    assert body["document"]["file_name"] == "原文.pdf"
    assert _chunk_sources(db, document.id) == {"pdf"}

    # 全文里的具体数值（元数据里没有）现在可以被检索到 → 证明补挂真正生效
    hits = rag.search_chunks(db, user=owner, query="volumetric energy density porosity", limit=5)
    assert hits and hits[0].document.id == document.id
    assert "55 J" in " ".join(hit.chunk.text for hit in hits)

    actions = list(
        db.scalars(
            select(AuditLog.action).where(AuditLog.target_id == str(document.id))
        ).all()
    )
    assert "document.fulltext.attach" in actions


def test_attach_fulltext_replaces_previous_file(client, db, make_user, bearer, make_document):
    """再次补挂：替换旧原文并清理旧文件（不留孤儿文件）。"""
    owner = make_user()
    headers = bearer(owner)
    document = make_document(owner=owner)
    chunking.build_chunks(db, document)

    first = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=headers,
        files={"file": ("first.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
    )
    assert first.status_code == 200
    db.expire_all()  # 让当前会话丢弃身份映射里的旧对象，读到接口写入的新状态
    first_key = db.get(Document, document.id).file_key
    assert first_key and storage.resolve(first_key).is_file()

    second = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=headers,
        files={
            "file": (
                "second.pdf",
                _pdf_with_text(FULLTEXT + " Additional sentence about melt pool monitoring."),
                "application/pdf",
            )
        },
    )
    assert second.status_code == 200
    assert second.json()["replaced"] is True

    db.expire_all()
    refreshed = db.get(Document, document.id)
    assert refreshed.file_key != first_key
    assert refreshed.file_name == "second.pdf"
    assert not storage.resolve(first_key).is_file(), "旧原文文件应被清理"


def test_attach_fulltext_rejects_scan_without_text_layer(
    client, db, make_user, bearer, make_document
):
    """扫描版/无文本层 PDF → 422，且文献状态与文件存储都不留痕。"""
    owner = make_user()
    headers = bearer(owner)
    document = make_document(owner=owner)
    chunking.build_chunks(db, document)
    before_files = _stored_file_count()

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=headers,
        files={"file": ("扫描件.pdf", _blank_pdf(), "application/pdf")},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "PDF_NO_TEXT_LAYER"
    refreshed = db.get(Document, document.id)
    assert refreshed.file_key is None
    assert _chunk_sources(db, document.id) == {"metadata"}
    assert _stored_file_count() == before_files, "失败时不得留下残留文件"

    failures = list(
        db.scalars(
            select(AuditLog).where(
                AuditLog.action == "document.fulltext.attach", AuditLog.result == "failure"
            )
        ).all()
    )
    assert failures, "失败也要写审计"


def test_attach_fulltext_rejects_non_pdf(client, db, make_user, bearer, make_document):
    """只接受 PDF：其它类型 415。"""
    owner = make_user()
    headers = bearer(owner)
    document = make_document(owner=owner)

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=headers,
        files={"file": ("原文.docx", b"not-a-pdf", "application/msword")},
    )

    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_FILE_TYPE"


def test_attach_fulltext_forbidden_for_others_document(
    client, db, make_user, bearer, make_document
):
    """他人文献（团队可见）不得补挂 → 403。"""
    owner = make_user(email="ft-owner@imut.edu.cn")
    other = make_user(email="ft-other@imut.edu.cn")
    document = make_document(owner=owner, visibility="team")

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=bearer(other),
        files={"file": ("原文.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
    )

    assert response.status_code == 403


def test_attach_fulltext_hides_invisible_document(client, db, make_user, bearer, make_document):
    """他人私有文献：按 404 处理，不泄露存在性。"""
    owner = make_user(email="ft-private@imut.edu.cn")
    other = make_user(email="ft-intruder@imut.edu.cn")
    document = make_document(owner=owner, visibility="private")

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        headers=bearer(other),
        files={"file": ("原文.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
    )

    assert response.status_code == 404


def test_attach_fulltext_requires_authentication(client, make_user, make_document):
    """未登录 → 401。"""
    owner = make_user()
    document = make_document(owner=owner)

    response = client.post(
        f"{LIB}/{document.id}/fulltext",
        files={"file": ("原文.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
    )

    assert response.status_code == 401


def test_bulk_script_matches_by_doi_then_title(db, make_user, make_document):
    """批量脚本的匹配规则：DOI 归一化优先 → 归一化标题；匹配不到就如实返回 none。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import attach_fulltext as attach_script

    owner = make_user()
    document = make_document(owner=owner, title="Laser powder bed fusion porosity study")
    document.doi = "10.1016/j.addma.2019.03.004"
    db.commit()

    found, how = attach_script.match_document(
        db, doi="https://doi.org/10.1016/J.ADdma.2019.03.004", title=None
    )
    assert found is not None and found.id == document.id and how == "doi"

    found_by_title, how_by_title = attach_script.match_document(
        db, doi=None, title="Laser   Powder Bed Fusion Porosity Study"
    )
    assert found_by_title is not None and found_by_title.id == document.id
    assert how_by_title == "title"

    missed, how_missed = attach_script.match_document(
        db, doi="10.9999/not-in-library", title="完全不相关的标题"
    )
    assert missed is None and how_missed == "none"
