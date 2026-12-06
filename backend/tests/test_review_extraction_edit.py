"""抽取表单元格编辑（B4-2）的测试。

守四件事：

1. **改了就真的存在**（刷新还在）—— 这是用户唯一能验证的方式；
2. **状态要跟着变**：非空 → `edited`，清空 → `cleared`，不能继续标成 `ok`；
   否则人工补的内容会被下一次读表的人当成「原文写过的」；
3. **有记录**：每次改动一笔，前后值都在；没改动不记账；
4. **越权与不可编辑**要挡在入口（404 / 409 / 422），不能静默改到别人的稿子。
"""

from __future__ import annotations

import uuid

import pytest

from app.models.review import Review
from app.services import review_edit
from app.services.review_extract import CELL_CLEARED, CELL_EDITED, EXTRACTED_STATUSES

REVIEWS = "/api/v1/reviews"


def _cell(text: str = "激光功率 200–300 W", status: str = "ok", keys: list[str] | None = None) -> dict:
    return {
        "text": text,
        "keys": keys if keys is not None else (["K1"] if text else []),
        "invalid_keys": [],
        "status": status,
    }


def _table(status: str = "ok") -> dict:
    return {
        "status": status,
        "reason": None if status == "ok" else "模型调用失败",
        "dimensions": ["方法", "样本"],
        "rows": [
            {
                "document_id": "11111111-1111-1111-1111-111111111111",
                "document_title": "第一篇",
                "year": 2024,
                "venue": "AM",
                "cells": {
                    "方法": _cell(),
                    "样本": _cell("", "not_reported"),
                },
                "note": "",
            },
            {
                "document_id": "22222222-2222-2222-2222-222222222222",
                "document_title": "第二篇",
                "year": 2023,
                "venue": "JMP",
                "cells": {
                    "方法": _cell("同轴送粉", "unsourced", []),
                    "样本": _cell("30 组试样"),
                },
                "note": "",
            },
        ],
        "summary": {
            "documents": 2,
            "cells": 4,
            "ok": 2,
            "unsourced": 1,
            "not_reported": 1,
            "edited": 0,
            "cleared": 0,
        },
        "model": "stub",
        "prompt_version": "v1",
    }


def _make_review(db, user, *, table_status: str = "ok", status: str = "completed") -> Review:
    review = Review(
        title="提取表编辑测试",
        topic="激光熔覆",
        status=status,
        owner_id=user.id,
        doc_ids=[],
        document_count=2,
        chunk_count=4,
        content={"sections": [], "extraction_table": _table(table_status)},
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


FIRST_DOC = "11111111-1111-1111-1111-111111111111"


class TestUpdateCell:
    def test_edit_persists_and_status_becomes_edited(self, client, db, make_user, bearer):
        user = make_user(email="b42-a@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "我自己改的方法描述"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["cell"]["status"] == "edited"
        assert resp.json()["cell"]["text"] == "我自己改的方法描述"

        # 重新拉详情：刷新后还在（这是用户唯一能验证的方式）
        detail = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        cell = detail["extraction_table"]["rows"][0]["cells"]["方法"]
        assert cell["text"] == "我自己改的方法描述"
        assert cell["status"] == "edited"
        assert cell["original_text"] == "激光功率 200–300 W"
        # 原抽取依据保留：点角标仍要能回原文
        assert cell["keys"] == ["K1"]

    def test_clear_marks_cleared_not_not_reported(self, client, db, make_user, bearer):
        """人工清空 ≠ 原文未写。两者都显示成空白的话，下一个人不知道该不该补。"""
        user = make_user(email="b42-b@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "   "},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["cell"]["status"] == "cleared"
        assert resp.json()["cell"]["text"] == ""

    def test_fill_not_reported_cell(self, client, db, make_user, bearer):
        """把「原文未写」补上：状态从 not_reported 变 edited，原值为空串。"""
        user = make_user(email="b42-c@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "样本", "text": "30 组拉伸试样"},
        )
        assert resp.status_code == 200, resp.text
        cell = resp.json()["cell"]
        assert cell["status"] == "edited"
        assert cell["original_text"] == ""

    def test_no_op_is_not_recorded(self, client, db, make_user, bearer):
        """失焦保存频率很高：文本没变就不该写记录，否则真正的两笔被淹没。"""
        user = make_user(email="b42-d@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "激光功率 200–300 W"},
        )
        assert resp.status_code == 200
        assert resp.json()["edits_total"] == 0
        assert resp.json()["cell"]["status"] == "ok", "空点不该把状态改成 edited"

    def test_summary_recounted(self, client, db, make_user, bearer):
        user = make_user(email="b42-e@imut.edu.cn")
        review = _make_review(db, user)

        body = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "样本", "text": "补上的样本"},
        ).json()
        summary = body["summary"]
        assert summary["not_reported"] == 0
        assert summary["edited"] == 1
        assert summary["ok"] == 2  # 另一篇的样本仍是 ok
        assert summary["cells"] == 4

    def test_second_edit_keeps_first_original(self, client, db, make_user, bearer):
        """改两次：original_text 永远是**第一次**修改前的值。"""
        user = make_user(email="b42-f@imut.edu.cn")
        review = _make_review(db, user)

        client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "第一版"},
        )
        body = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "第二版"},
        ).json()
        assert body["cell"]["original_text"] == "激光功率 200–300 W"
        assert body["edits_total"] == 2

        edits = client.get(f"{REVIEWS}/{review.id}/extraction/edits", headers=bearer(user)).json()
        assert edits["total"] == 2
        # 倒序：最近一次在最上面
        assert edits["items"][0]["new_text"] == "第二版"
        assert edits["items"][0]["old_text"] == "第一版"
        assert edits["items"][1]["old_status"] == "ok"
        assert edits["items"][1]["new_status"] == "edited"

    def test_unknown_dimension_404(self, client, db, make_user, bearer):
        user = make_user(email="b42-g@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "不存在的维度", "text": "x"},
        )
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "EXTRACTION_CELL_NOT_FOUND"

    def test_unknown_document_404(self, client, db, make_user, bearer):
        user = make_user(email="b42-h@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={
                "document_id": str(uuid.uuid4()),
                "dimension": "方法",
                "text": "x",
            },
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "EXTRACTION_ROW_NOT_FOUND"

    def test_no_table_422(self, client, db, make_user, bearer):
        user = make_user(email="b42-i@imut.edu.cn")
        review = _make_review(db, user)
        review.content = {"sections": []}
        db.commit()

        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "x"},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "EXTRACTION_TABLE_MISSING"

    def test_unavailable_table_422(self, client, db, make_user, bearer):
        user = make_user(email="b42-j@imut.edu.cn")
        review = _make_review(db, user, table_status="unavailable")
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "x"},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "EXTRACTION_TABLE_UNAVAILABLE"

    def test_generating_review_409(self, client, db, make_user, bearer):
        user = make_user(email="b42-k@imut.edu.cn")
        review = _make_review(db, user, status="generating")
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "x"},
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "REVIEW_NOT_EDITABLE"

    def test_other_users_review_404(self, client, db, make_user, bearer):
        owner = make_user(email="b42-l1@imut.edu.cn")
        other = make_user(email="b42-l2@imut.edu.cn")
        review = _make_review(db, owner)
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(other),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "x"},
        )
        assert resp.status_code == 404, "别人的综述一律 404（不泄露存在性）"

    def test_too_long_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b42-m@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "长" * 501},
        )
        assert resp.status_code == 422

    def test_audit_written(self, client, db, make_user, bearer):
        from sqlalchemy import select

        from app.models.audit import AuditLog

        user = make_user(email="b42-n@imut.edu.cn")
        review = _make_review(db, user)
        client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "审计"},
        )
        db.expire_all()
        row = db.scalars(
            select(AuditLog).where(AuditLog.action == "review.extraction_edit")
        ).all()[-1]
        assert row.detail["dimension"] == "方法"
        assert row.detail["status"] == "edited"
        # 正文不进审计：表格正文很长，逐字落账会让日志表膨胀
        assert "审计" not in str(row.detail)


class TestEditsApi:
    def test_total_and_limit(self, client, db, make_user, bearer):
        user = make_user(email="b42-o@imut.edu.cn")
        review = _make_review(db, user)
        for index in range(3):
            client.patch(
                f"{REVIEWS}/{review.id}/extraction/cells",
                headers=bearer(user),
                json={"document_id": FIRST_DOC, "dimension": "方法", "text": f"第 {index} 版"},
            )
        body = client.get(
            f"{REVIEWS}/{review.id}/extraction/edits?limit=2", headers=bearer(user)
        ).json()
        assert len(body["items"]) == 2
        assert body["total"] == 3, "total 不该被 limit 截断"

    def test_editor_name_present(self, client, db, make_user, bearer):
        user = make_user(email="b42-p@imut.edu.cn", full_name="组员A")
        review = _make_review(db, user)
        client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "x"},
        )
        body = client.get(f"{REVIEWS}/{review.id}/extraction/edits", headers=bearer(user)).json()
        assert body["items"][0]["editor_display_name"] == "组员A"

    def test_other_user_cannot_read_edits(self, client, db, make_user, bearer):
        owner = make_user(email="b42-q1@imut.edu.cn")
        other = make_user(email="b42-q2@imut.edu.cn")
        review = _make_review(db, owner)
        resp = client.get(f"{REVIEWS}/{review.id}/extraction/edits", headers=bearer(other))
        assert resp.status_code == 404


class TestExportMarksEdits:
    """人工改过的格子导出时要带标记 —— 导师看到的是那份 Word。"""

    def test_latex_marks_edited(self, client, db, make_user, bearer):
        user = make_user(email="b42-r@imut.edu.cn")
        review = _make_review(db, user)
        client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": "人工改过的内容"},
        )
        db.refresh(review)
        from app.services import review_export

        text = review_export.to_latex(review)
        assert "人工改过的内容（人工修改）" in text

    def test_docx_marks_cleared(self, client, db, make_user, bearer):
        user = make_user(email="b42-s@imut.edu.cn")
        review = _make_review(db, user)
        client.patch(
            f"{REVIEWS}/{review.id}/extraction/cells",
            headers=bearer(user),
            json={"document_id": FIRST_DOC, "dimension": "方法", "text": ""},
        )
        db.refresh(review)
        from io import BytesIO

        from docx import Document

        from app.services import review_export

        document = Document(BytesIO(review_export.to_docx(review)))
        cells = [cell.text for row in document.tables[0].rows for cell in row.cells]
        assert "已人工清空" in cells, "清空与「原文未写」在导出里也必须分开"


def test_status_vocabulary_is_shared():
    """状态词汇表只有一处定义：前后端与导出都读它。"""
    assert CELL_EDITED == "edited"
    assert CELL_CLEARED == "cleared"
    assert "ok" in EXTRACTED_STATUSES
