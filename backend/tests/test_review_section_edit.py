"""章节正文保存（B4-5）的测试。

守四件事：

1. **保存落到库里**（刷新还在）—— 用户唯一能验证的方式；
2. **乐观锁真的拦**：两个标签页改同一节，后保存的 409，不静默覆盖；
   改**不同**节不该冲突（否则正常协作会被误伤）；
3. **校验数字跟着重算**：删掉带 `[K3]` 的句子后，可溯源率的分母必须变
   —— 不重算的话界面上的比例统计的是一份已经不存在的文本；
4. **边界清楚**：空正文 422、越界序号 404、别人的综述 404、未完成 409。
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.models.review import Review

REVIEWS = "/api/v1/reviews"


def _citation(key: str, document_id: str, title: str = "一篇") -> dict:
    return {
        "key": key,
        "chunk_id": str(uuid.uuid4()),
        "document_id": document_id,
        "document_title": title,
        "authors": [],
        "year": 2024,
        "venue": "AM",
        "chunk_index": 0,
        "char_start": 0,
        "char_end": 10,
        "snippet": f"{title} 的片段 {key}",
    }


def _content() -> dict:
    return {
        "sections": [
            {
                "key": "background",
                "heading": "研究背景与问题",
                "content": "背景一句话 [K1]，另一句也带引用 [K2]。",
                "citations": ["K1", "K2"],
                "used_documents": [
                    {"document_id": "d1", "title": "第一篇", "row_number": 1, "via": "both"}
                ],
                "declared_rows": [1],
                "out_of_scope_keys": [],
                "row_pool": [1],
                "revision": 1,
            },
            {
                "key": "methods",
                "heading": "主要方法路线",
                "content": "方法一句话 [K1]。",
                "citations": ["K1"],
                "used_documents": [
                    {"document_id": "d1", "title": "第一篇", "row_number": 1, "via": "declared"}
                ],
                "declared_rows": [1],
                "out_of_scope_keys": [],
                "row_pool": [1],
                "revision": 3,
            },
        ],
        "citations": [_citation("K1", "d1"), _citation("K2", "d1")],
        "extraction_table": {
            "status": "ok",
            "dimensions": ["方法"],
            "rows": [
                {
                    "document_id": "d1",
                    "document_title": "第一篇",
                    "year": 2024,
                    "venue": "AM",
                    "cells": {"方法": {"text": "激光", "keys": ["K1"], "invalid_keys": [], "status": "ok"}},
                    "note": "",
                }
            ],
            "summary": {"documents": 1, "cells": 1, "ok": 1, "unsourced": 0, "not_reported": 0},
            "model": "stub",
            "prompt_version": "v1",
        },
        "generation_mode": "per_section",
        "claim_audit": {"total_sentences": 2, "cited_sentences": 2, "orphan_sentences": 0, "problems": []},
        "citation_check": {
            "total_citations": 3,
            "traceable_citations": 3,
            "traceable_rate": 1.0,
            "untraceable_sections": 0,
            "sections": [],
        },
    }


def _make_review(db, user, *, status: str = "completed") -> Review:
    review = Review(
        title="章节保存测试",
        topic="激光熔覆",
        status=status,
        owner_id=user.id,
        doc_ids=[],
        document_count=1,
        chunk_count=2,
        content=_content(),
        prompt_version="review-v2/review-section-v1",
    )
    review.citation_total = 3
    review.citation_traceable = 3
    review.traceable_rate = 1.0
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


class TestSaveSection:
    def test_save_persists(self, client, db, make_user, bearer):
        user = make_user(email="b45-a@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "我自己重写的背景 [K1]。", "revision": 1},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["revision"] == 2
        assert body["section"]["content"] == "我自己重写的背景 [K1]。"
        assert body["section"]["citations"] == ["K1"]

        detail = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        assert detail["sections"][0]["content"] == "我自己重写的背景 [K1]。"
        # 顺序不能乱：改第 0 节不该动第 1 节
        assert detail["sections"][1]["content"] == "方法一句话 [K1]。"

    def test_citations_recomputed_from_text(self, client, db, make_user, bearer):
        """引用键从新正文重抽，不是沿用旧列表。"""
        user = make_user(email="b45-b@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "只引一处 [K2]，另一处 [K1] 也引了。", "revision": 1},
        )
        assert resp.json()["section"]["citations"] == ["K1", "K2"]

        resp2 = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "现在只剩一处 [K1]。", "revision": 2},
        )
        assert resp2.json()["section"]["citations"] == ["K1"]

    def test_traceable_rate_recomputed(self, client, db, make_user, bearer):
        """删掉带引用的句子后，可溯源率的分母必须变。"""
        user = make_user(email="b45-c@imut.edu.cn")
        review = _make_review(db, user)

        body = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "改完后这一节一个引用都没有。", "revision": 1},
        ).json()
        # 第 1 节还剩 1 处 [K1]
        assert body["citation_check"]["total_citations"] == 1, body["citation_check"]
        assert body["traceable_rate"] == 1.0

        db.refresh(review)
        assert review.citation_total == 1

    def test_out_of_scope_flagged_after_edit(self, client, db, make_user, bearer):
        """人工补了一个不属于这一节的编号 → 标出来，不静默通过。"""
        user = make_user(email="b45-d@imut.edu.cn")
        content = _content()
        content["citations"].append(_citation("K9", "d9", "别篇"))
        review = _make_review(db, user)
        review.content = content
        db.commit()

        body = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "引入了别篇的编号 [K9]。", "revision": 1},
        ).json()
        assert body["section"]["out_of_scope_keys"] == ["K9"]

    def test_without_revision_still_saves(self, client, db, make_user, bearer):
        """不带 revision = 无条件覆盖。合法（脚本/导入场景），但要能跑。"""
        user = make_user(email="b45-e@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "不带版本的保存 [K1]。"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["revision"] == 2


class TestOptimisticLock:
    def test_stale_revision_conflicts(self, client, db, make_user, bearer):
        user = make_user(email="b45-f@imut.edu.cn")
        review = _make_review(db, user)
        # 第一节 revision 是 1，前端却拿旧的 0 → 冲突
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "覆盖", "revision": 0},
        )
        assert resp.status_code == 422, "revision 下限 1 由 schema 挡住"

    def test_second_tab_conflicts(self, client, db, make_user, bearer):
        """两个标签页都读到 rev=1，第二个保存必须 409（不静默覆盖）。"""
        user = make_user(email="b45-g@imut.edu.cn")
        review = _make_review(db, user)

        first = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "标签页 A 的版本 [K1]", "revision": 1},
        )
        assert first.status_code == 200

        second = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "标签页 B 的版本 [K2]", "revision": 1},
        )
        assert second.status_code == 409, second.text
        body = second.json()
        assert body["code"] == "SECTION_REVISION_CONFLICT"
        assert body["detail"]["current_revision"] == 2

        # 库里的内容仍是 A 的：B 没有覆盖成功
        detail = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        assert detail["sections"][0]["content"] == "标签页 A 的版本 [K1]"

    def test_different_sections_do_not_conflict(self, client, db, make_user, bearer):
        """改不同节不该冲突 —— 否则两人协作会被误伤。"""
        user = make_user(email="b45-h@imut.edu.cn")
        review = _make_review(db, user)
        assert (
            client.put(
                f"{REVIEWS}/{review.id}/sections/0",
                headers=bearer(user),
                json={"content": "A 改第一节 [K1]", "revision": 1},
            ).status_code
            == 200
        )
        # 第二节的 revision 是 3（与第一节无关）
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/1",
            headers=bearer(user),
            json={"content": "B 改第二节 [K1]", "revision": 3},
        )
        assert resp.status_code == 200, resp.text

    def test_revision_increments_each_save(self, client, db, make_user, bearer):
        user = make_user(email="b45-i@imut.edu.cn")
        review = _make_review(db, user)
        revisions = []
        for _ in range(3):
            body = client.put(
                f"{REVIEWS}/{review.id}/sections/1",
                headers=bearer(user),
                json={"content": "同一节改三次 [K1]"},
            ).json()
            revisions.append(body["revision"])
        assert revisions == [4, 5, 6], "第二节初始 rev=3"


class TestBoundaries:
    def test_empty_content_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b45-j@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "   "},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] in {"SECTION_EMPTY"} or "String should have" in resp.text

    def test_index_out_of_range(self, client, db, make_user, bearer):
        user = make_user(email="b45-k@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/9",
            headers=bearer(user),
            json={"content": "x"},
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "SECTION_NOT_FOUND"

    def test_negative_index(self, client, db, make_user, bearer):
        user = make_user(email="b45-l@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/-1",
            headers=bearer(user),
            json={"content": "x"},
        )
        assert resp.status_code == 404

    def test_generating_review_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b45-m@imut.edu.cn")
        review = _make_review(db, user, status="generating")
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "x"},
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "REVIEW_NOT_EDITABLE"

    def test_other_user_404(self, client, db, make_user, bearer):
        owner = make_user(email="b45-n1@imut.edu.cn")
        other = make_user(email="b45-n2@imut.edu.cn")
        review = _make_review(db, owner)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(other),
            json={"content": "x"},
        )
        assert resp.status_code == 404

    def test_legacy_review_without_sections(self, client, db, make_user, bearer):
        user = make_user(email="b45-o@imut.edu.cn")
        review = _make_review(db, user)
        review.content = {"citation_check": {}}
        db.commit()
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "x"},
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "REVIEW_NO_SECTIONS"

    def test_too_long(self, client, db, make_user, bearer):
        user = make_user(email="b45-p@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "长" * 20001},
        )
        assert resp.status_code == 422


class TestAudit:
    def test_audit_written(self, client, db, make_user, bearer):
        from sqlalchemy import select

        from app.models.audit import AuditLog

        user = make_user(email="b45-q@imut.edu.cn")
        review = _make_review(db, user)
        client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "审计用的正文 [K1]", "revision": 1},
        )
        db.expire_all()
        row = db.scalars(
            select(AuditLog).where(AuditLog.action == "review.section_edit")
        ).all()[-1]
        assert row.detail["index"] == 0
        assert row.detail["revision"] == 2
        # 正文不进审计（很长，且本来就在 reviews.content 里）
        assert "审计用的正文" not in json.dumps(row.detail, ensure_ascii=False)


def test_revision_defaults_to_one_for_legacy_sections(db, make_user):
    """老综述的章节没有 `revision` 字段：**当成 1**，不能让保存直接 500。"""
    user = make_user(email="b45-r@imut.edu.cn")
    review = _make_review(db, user)
    content = review.content
    del content["sections"][0]["revision"]
    review.content = content
    db.commit()

    from app.services import review_edit

    section = review_edit.update_section(
        db, review=review, editor=user, index=0, content="老数据也能改 [K1]", expected_revision=1
    )
    assert section["revision"] == 2


def test_recheck_ignores_extraction_table(client, db, make_user, bearer):
    """重算引用数时**不能把抽取表的 `[K#]` 数进去**。

    `validate_citations` 会把整个 content 拍平成文本。`extraction_table` 的
    单元格里也有 `[K3]` 这类标记 —— 一起数进去分母凭空翻倍（实测 61 → 104），
    而可溯源率仍是 1.0：**数字错了但看起来完全正常**，最难发现的一类。
    """
    user = make_user(email="b45-s@imut.edu.cn")
    review = _make_review(db, user)
    # 让表格里塞满引用标记（真实数据就是这样）
    import copy

    content = copy.deepcopy(review.content)
    content["extraction_table"]["rows"][0]["cells"]["方法"]["text"] = "激光 [K1][K2]" * 20
    review.content = content
    db.commit()

    body = client.put(
        f"{REVIEWS}/{review.id}/sections/0",
        headers=bearer(user),
        json={"content": "这一节只有一处引用 [K1]。", "revision": 1},
    ).json()
    # 第 0 节 1 处 + 第 1 节 1 处 = 2；表格里的 40 处不算
    assert body["citation_check"]["total_citations"] == 2, body["citation_check"]


def test_recheck_counts_research_gaps(client, db, make_user, bearer):
    """`research_gaps` 也是界面上的一段文字，**必须算进引用数**。

    漏掉它会让「改一个字 → 总引用从 61 变 57」：用户以为系统丢了东西，
    而实际是两处统计口径不一致（生成时算、重算时不算）。
    """
    user = make_user(email="b45-t@imut.edu.cn")
    review = _make_review(db, user)
    # **必须换一个对象再赋值**：原地改 JSON 列的嵌套 dict，SQLAlchemy 检测不到
    # 变化（比的是对象身份），commit 会静默不写库 —— 测试里踩过好几次
    content = dict(review.content)
    content["research_gaps"] = ["需要更多跨材料验证 [K1][K2]。"]
    review.content = content
    db.commit()

    body = client.put(
        f"{REVIEWS}/{review.id}/sections/0",
        headers=bearer(user),
        json={"content": "一节一处 [K1]。", "revision": 1},
    ).json()
    # 第 0 节 1 + 第 1 节 1 + 空白 2 = 4
    assert body["citation_check"]["total_citations"] == 4, body["citation_check"]
