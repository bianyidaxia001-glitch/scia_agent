"""文献矩阵（P1，2026-12-16）的测试。

守三件事（验收判据里的三条）：

1. **无摘要的文献不送模型、不编**：行保留、格 `no_source`、题录照常；
2. **「资料不足」归一成空格**：不把四个字当内容填进格子里；
3. **可编辑、可导出**：PATCH 一格 → status=edited；导出 docx 有表头。
"""

from __future__ import annotations

import io

import pytest

from app.models.matrix import MATRIX_READY, DocMatrix
from app.services import matrix as matrix_service
from app.services.matrix import (
    CELL_EDITED,
    CELL_NO_SOURCE,
    CELL_NOT_REPORTED,
    CELL_OK,
)

MATRICES = "/api/v1/matrices"


def _fake_chat(rows: list[dict], capture: dict | None = None):
    """替换 chat_json：返回给定的 rows，同时把 prompt 记进 capture（供断言用）。"""

    def _chat(*, system: str, user: str, **kwargs):
        if capture is not None:
            capture["user"] = user
            capture["system"] = system
        return {"rows": rows}, "stub-model"

    return _chat


def _blank_doc(db, make_document, owner, *, title: str):
    """造一篇**没有摘要**的文献。

    `make_document(abstract="")` 拿不到空摘要 —— 它内部 `abstract or 默认样例段落`，
    空串会回落到样例文本。所以建完再清空。
    """
    doc = make_document(owner=owner, title=title)
    doc.abstract = ""
    db.commit()
    db.refresh(doc)
    return doc


def _row(number: int, **cells: str) -> dict:
    return {"document": number, "cells": {dim: cells.get(dim, "资料不足") for dim in matrix_service.DIMENSIONS}}


class TestDimensions:
    def test_five_columns(self):
        assert matrix_service.DIMENSIONS == ("研究对象", "数据", "方法", "结论", "不足")


class TestNormalizeCell:
    @pytest.mark.parametrize("text", ["", "  ", "资料不足", "未提及", "无", "—", "不详"])
    def test_blank_markers_become_empty(self, text):
        cell = matrix_service._normalize_cell(text)
        assert cell == {"text": "", "status": CELL_NOT_REPORTED}

    def test_real_content_kept(self):
        cell = matrix_service._normalize_cell("  用 2010–2020 年 A 股面板数据做双重差分  ")
        assert cell["status"] == CELL_OK
        assert cell["text"] == "用 2010–2020 年 A 股面板数据做双重差分"

    def test_long_sentence_with_marker_is_content(self):
        """长句里带「未提及」不算空缺（与 review_extract 同判据）。"""
        cell = matrix_service._normalize_cell("该文未提及温度场，但给出了应力分布的具体数值")
        assert cell["status"] == CELL_OK

    def test_long_text_truncated(self):
        cell = matrix_service._normalize_cell("字" * 500)
        assert len(cell["text"]) == matrix_service.MAX_CELL_CHARS + 1  # + 省略号
        assert cell["text"].endswith("…")


class TestFillMatrix:
    def test_rows_filled_from_model(self, db, make_user, make_document, monkeypatch):
        user = make_user()
        doc = make_document(owner=user, abstract="本文用 300 家上市公司面板数据，研究数字化转型对创新的影响。")
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])

        monkeypatch.setattr(
            "app.services.matrix.chat_json",
            _fake_chat([_row(1, 研究对象="数字化转型与企业创新", 数据="300 家上市公司面板数据", 方法="双重差分", 结论="显著促进", 不足="资料不足")]),
        )
        matrix = matrix_service.fill_matrix(db, matrix)

        assert matrix.status == MATRIX_READY
        assert matrix.model == "stub-model"
        row = matrix.rows[0]
        assert row["cells"]["方法"] == {"text": "双重差分", "status": CELL_OK}
        assert row["cells"]["不足"] == {"text": "", "status": CELL_NOT_REPORTED}

    def test_no_abstract_doc_is_no_source_and_not_sent_to_model(self, db, make_user, make_document, monkeypatch):
        user = make_user()
        with_abs = make_document(owner=user, title="有摘要的", abstract="摘要内容：用 200 个样本做了回归。")
        without_abs = _blank_doc(db, make_document, user, title="无摘要的")

        capture: dict = {}
        monkeypatch.setattr(
            "app.services.matrix.chat_json",
            _fake_chat([_row(1, 方法="回归")], capture=capture),
        )
        matrix = matrix_service.create_matrix(
            db, owner=user, doc_ids=[str(with_abs.id), str(without_abs.id)]
        )
        matrix = matrix_service.fill_matrix(db, matrix)

        # 无摘要那行：不送模型、格是 no_source、题录还在
        blank = next(row for row in matrix.rows if row["title"] == "无摘要的")
        assert blank["cells"]["方法"]["status"] == CELL_NO_SOURCE
        assert blank["cells"]["方法"]["text"] == ""
        assert blank["note"] != ""
        # 提示词里没有「无摘要的」这篇
        assert "无摘要的" not in capture["user"]
        assert "有摘要的" in capture["user"]

    def test_all_docs_without_abstract_skips_model(self, db, make_user, make_document, monkeypatch):
        user = make_user()
        doc = _blank_doc(db, make_document, user, title="无摘要的")
        called = {"n": 0}

        def _boom(*args, **kwargs):
            called["n"] += 1
            raise AssertionError("不该调模型")

        monkeypatch.setattr("app.services.matrix.chat_json", _boom)
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        matrix = matrix_service.fill_matrix(db, matrix)

        assert called["n"] == 0
        assert matrix.status == MATRIX_READY
        assert matrix.rows[0]["cells"]["方法"]["status"] == CELL_NO_SOURCE

    def test_model_missing_row_is_blank_with_note(self, db, make_user, make_document, monkeypatch):
        """模型漏返回某一篇：整行 not_reported + note 说明，不猜。"""
        user = make_user()
        d1 = make_document(owner=user, title="第一篇", abstract="摘要一。")
        d2 = make_document(owner=user, title="第二篇", abstract="摘要二。")
        monkeypatch.setattr("app.services.matrix.chat_json", _fake_chat([_row(1, 方法="回归")]))
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(d1.id), str(d2.id)])
        matrix = matrix_service.fill_matrix(db, matrix)

        second = matrix.rows[1]
        assert second["cells"]["方法"]["status"] == CELL_NOT_REPORTED
        assert "模型未返回" in second["note"]

    def test_llm_error_marks_failed_and_raises(self, db, make_user, make_document, monkeypatch):
        from app.core.errors import ApiError
        from app.services.llm import LLMError

        user = make_user()
        doc = make_document(owner=user, abstract="摘要。")

        def _fail(*args, **kwargs):
            raise LLMError("连接超时", kind="network")

        monkeypatch.setattr("app.services.matrix.chat_json", _fail)
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        with pytest.raises(ApiError) as exc:
            matrix_service.fill_matrix(db, matrix)
        assert exc.value.code == "LLM_FAILED"
        db.refresh(matrix)
        assert matrix.status == "failed"
        assert "连接超时" in (matrix.error or "")


class TestUpdateCell:
    def test_edit_marks_edited(self, db, make_user, make_document, monkeypatch):
        user = make_user()
        doc = make_document(owner=user, abstract="摘要。")
        monkeypatch.setattr("app.services.matrix.chat_json", _fake_chat([_row(1, 方法="回归")]))
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        matrix = matrix_service.fill_matrix(db, matrix)

        matrix = matrix_service.update_cell(
            db, matrix, document_id=str(doc.id), dimension="方法", text=" 改为双重差分 "
        )
        cell = matrix.rows[0]["cells"]["方法"]
        assert cell == {"text": "改为双重差分", "status": CELL_EDITED}

    def test_unknown_dimension_422(self, db, make_user, make_document):
        from app.core.errors import ApiError

        user = make_user()
        doc = make_document(owner=user, abstract="摘要。")
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        with pytest.raises(ApiError) as exc:
            matrix_service.update_cell(db, matrix, document_id=str(doc.id), dimension="不存在", text="x")
        assert exc.value.status_code == 422


class TestDocxExport:
    def test_docx_has_header_and_rows(self, db, make_user, make_document, monkeypatch):
        from docx import Document as DocxDocument

        user = make_user()
        doc = make_document(owner=user, abstract="摘要。", authors=["张三", "李四"], year=2021)
        monkeypatch.setattr(
            "app.services.matrix.chat_json",
            _fake_chat([_row(1, 方法="双重差分", 结论="显著")]),
        )
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        matrix = matrix_service.fill_matrix(db, matrix)

        data = matrix_service.to_docx(matrix)
        parsed = DocxDocument(io.BytesIO(data))
        assert len(parsed.tables) == 1
        header = [cell.text for cell in parsed.tables[0].rows[0].cells]
        assert header == ["文献", "作者（年份）", "研究对象", "数据", "方法", "结论", "不足"]
        assert len(header) == 7
        first_row = [cell.text for cell in parsed.tables[0].rows[1].cells]
        assert first_row[0] == "激光选区熔化工艺参数与致密度关系研究"
        assert first_row[1] == "张三，李四（2021）"
        # 模型说没写的格子导出为「—」
        assert "—" in first_row


class TestApi:
    def test_create_sync_and_crud(self, client, db, make_user, make_document, bearer, monkeypatch):
        user = make_user()
        doc = make_document(owner=user, abstract="摘要：用 50 家公司的样本做回归。")
        monkeypatch.setattr("app.services.matrix.chat_json", _fake_chat([_row(1, 方法="回归", 结论="正相关")]))

        resp = client.post(
            MATRICES,
            json={"doc_ids": [str(doc.id)]},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["status"] == "ready"
        assert body["doc_count"] == 1
        assert body["dimensions"] == list(matrix_service.DIMENSIONS)
        assert body["rows"][0]["cells"]["方法"]["text"] == "回归"

        matrix_id = body["id"]
        listed = client.get(MATRICES, headers=bearer(user))
        assert listed.status_code == 200
        assert any(item["id"] == matrix_id for item in listed.json())

        patched = client.patch(
            f"{MATRICES}/{matrix_id}/cells",
            json={"document_id": str(doc.id), "dimension": "方法", "text": "改成面板回归"},
            headers=bearer(user),
        )
        assert patched.status_code == 200
        assert patched.json()["rows"][0]["cells"]["方法"]["text"] == "改成面板回归"

        exported = client.get(f"{MATRICES}/{matrix_id}/export", headers=bearer(user))
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )

        deleted = client.delete(f"{MATRICES}/{matrix_id}", headers=bearer(user))
        assert deleted.status_code == 204
        assert client.get(f"{MATRICES}/{matrix_id}", headers=bearer(user)).status_code == 404

    def test_empty_doc_ids_rejected(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(MATRICES, json={"doc_ids": []}, headers=bearer(user))
        assert resp.status_code == 422

    def test_other_users_matrix_is_404(self, client, db, make_user, make_document, bearer, monkeypatch):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        doc = make_document(owner=owner, abstract="摘要。")
        monkeypatch.setattr("app.services.matrix.chat_json", _fake_chat([_row(1, 方法="回归")]))
        created = client.post(MATRICES, json={"doc_ids": [str(doc.id)]}, headers=bearer(owner))
        matrix_id = created.json()["id"]

        assert client.get(f"{MATRICES}/{matrix_id}", headers=bearer(other)).status_code == 404
        assert client.post(MATRICES, json={"doc_ids": [str(doc.id)]}, headers=bearer(other)).status_code == 404

    def test_export_before_ready_is_409(self, client, db, make_user, make_document, bearer):
        user = make_user()
        doc = make_document(owner=user, abstract="摘要。")
        matrix = matrix_service.create_matrix(db, owner=user, doc_ids=[str(doc.id)])
        resp = client.get(f"{MATRICES}/{matrix.id}/export", headers=bearer(user))
        assert resp.status_code == 409
