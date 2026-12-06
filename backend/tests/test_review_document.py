"""综述整篇编辑（B4-7）的测试。

守五件事，每件都对应一个「不做会静默出错」的场景：

1. **整篇一次改完**：标题 + 每节标题与正文 + 研究空白 + 时间线，一个请求落库；
2. **增删节**：加一节「结论」、删掉跑偏那节 —— 而且**删中间一节不许把依据串给邻居**
   （这是 `old_index` 存在的唯一理由）；
3. **乐观锁**：整篇一个 `doc_revision`；节级保存也会 bump 它，否则交叉编辑被放过；
4. **快照与回滚**：整篇保存前留一版；回滚连标题一起还原；回滚本身也留痕；
5. **重算**：改完可溯源率的分母跟着变。
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.models.review import Review
from app.models.review_version import ReviewVersion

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
                "content": "方法一句话 [K2]。",
                "citations": ["K2"],
                "used_documents": [
                    {"document_id": "d2", "title": "第二篇", "row_number": 2, "via": "declared"}
                ],
                "declared_rows": [2],
                "out_of_scope_keys": [],
                "row_pool": [2],
                "revision": 1,
            },
        ],
        "research_gaps": ["跨材料验证缺失 [K1]"],
        "timeline": [{"year": 2020, "event": "首次报道 [K1]"}],
        "citations": [_citation("K1", "d1"), _citation("K2", "d2")],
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
                },
                {
                    "document_id": "d2",
                    "document_title": "第二篇",
                    "year": 2023,
                    "venue": "JMP",
                    "cells": {"方法": {"text": "送粉", "keys": ["K2"], "invalid_keys": [], "status": "ok"}},
                    "note": "",
                },
            ],
            "summary": {"documents": 2, "cells": 2, "ok": 2, "unsourced": 0, "not_reported": 0},
            "model": "stub",
            "prompt_version": "v1",
        },
        "generation_mode": "per_section",
    }


def _make_review(db, user, *, title: str = "整篇编辑测试") -> Review:
    review = Review(
        title=title,
        topic="激光熔覆",
        status="completed",
        owner_id=user.id,
        doc_ids=[],
        document_count=2,
        chunk_count=2,
        content=_content(),
    )
    review.citation_total = 3
    review.citation_traceable = 3
    review.traceable_rate = 1.0
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


def _section(old_index: int | None, heading: str, content: str) -> dict:
    return {"old_index": old_index, "heading": heading, "content": content}


class TestWholeDocumentSave:
    def test_title_and_sections_saved(self, client, db, make_user, bearer):
        user = make_user(email="b47-a@imut.edu.cn")
        review = _make_review(db, user)

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "title": "激光选区熔化致密度研究进展",
                "sections": [
                    _section(0, "1 引言", "改写后的引言 [K1]。"),
                    _section(1, "2 方法", "改写后的方法 [K2]。"),
                ],
            },
        )
        assert body.status_code == 200, body.text
        detail = body.json()

        assert detail["title"] == "激光选区熔化致密度研究进展"
        assert [item["heading"] for item in detail["sections"]] == ["1 引言", "2 方法"]
        assert detail["sections"][0]["content"] == "改写后的引言 [K1]。"
        assert detail["doc_revision"] == 2

    def test_add_section_has_no_trace(self, client, db, make_user, bearer):
        """人工新加的节没有表格依据 —— 不该凭空继承上一节的 `used_documents`。"""
        user = make_user(email="b47-b@imut.edu.cn")
        review = _make_review(db, user)

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "sections": [
                    _section(0, "研究背景与问题", "背景 [K1]。"),
                    _section(1, "主要方法路线", "方法 [K2]。"),
                    _section(None, "结论", "本文梳理了三条路线。"),
                ]
            },
        ).json()

        added = body["sections"][2]
        assert added["heading"] == "结论"
        assert added["used_documents"] == []
        assert added["row_pool"] == []
        assert added["revision"] == 1, "新节从 1 开始"

    def test_delete_middle_keeps_neighbours_trace(self, client, db, make_user, bearer):
        """删掉中间一节，后面那节的依据必须跟着它自己走，不能被邻居顶替。

        按新下标取元数据就会错：删掉第 1 节后原第 2 节变成下标 1，
        它会把原第 1 节的依据接过去 —— 而界面上完全看不出来。
        """
        user = make_user(email="b47-c@imut.edu.cn")
        content = _content()
        content["sections"].append(
            {
                "key": "gaps",
                "heading": "研究空白与建议",
                "content": "空白一段 [K1]。",
                "citations": ["K1"],
                "used_documents": [
                    {"document_id": "d3", "title": "第三篇", "row_number": 3, "via": "declared"}
                ],
                "declared_rows": [3],
                "out_of_scope_keys": [],
                "row_pool": [],
                "revision": 1,
            }
        )
        review = _make_review(db, user)
        review.content = content
        db.commit()

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                # 丢掉第 1 节（主要方法路线），保留 0 与 2
                "sections": [
                    _section(0, "研究背景与问题", "背景 [K1]。"),
                    _section(2, "研究空白与建议", "空白一段 [K1]。"),
                ]
            },
        ).json()

        assert [item["heading"] for item in body["sections"]] == [
            "研究背景与问题",
            "研究空白与建议",
        ]
        remaining = body["sections"][1]
        assert [source["document_id"] for source in remaining["used_documents"]] == ["d3"], (
            "第二节必须还是第三篇的依据，不能变成第二篇"
        )

    def test_gaps_and_timeline_replaced(self, client, db, make_user, bearer):
        user = make_user(email="b47-d@imut.edu.cn")
        review = _make_review(db, user)

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "sections": [_section(0, "背景", "背景 [K1]。"), _section(1, "方法", "方法 [K2]。")],
                "research_gaps": ["空行一 [K1]", "   ", "空行二"],
                "timeline": [{"year": 2019, "event": "起步 [K1]"}, {"year": None, "event": "无年份"}],
            },
        ).json()

        assert body["research_gaps"] == ["空行一 [K1]", "空行二"], "空串要丢掉，不能出现空条目"
        assert [item["year"] for item in body["timeline"]] == [2019, None]

    def test_omitting_gaps_keeps_them(self, client, db, make_user, bearer):
        """不传 `research_gaps` = 保持原样（不是清空）。"""
        user = make_user(email="b47-e@imut.edu.cn")
        review = _make_review(db, user)

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={"sections": [_section(0, "背景", "背景 [K1]。"), _section(1, "方法", "方法 [K2]。")]},
        ).json()
        assert body["research_gaps"] == ["跨材料验证缺失 [K1]"]
        assert body["timeline"][0]["year"] == 2020

    def test_citations_recomputed_and_rate_changes(self, client, db, make_user, bearer):
        """删掉带引用的句子 → 分母必须变（与 B4-5 同一口径）。"""
        user = make_user(email="b47-f@imut.edu.cn")
        review = _make_review(db, user)
        before = review.citation_total

        body = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "sections": [
                    _section(0, "背景", "现在这一节没有任何引用。"),
                    _section(1, "方法", "方法 [K2]。"),
                ],
                "research_gaps": [],
                "timeline": [],
            },
        ).json()

        assert before == 3
        assert body["citation_check"]["total_citations"] == 1, body["citation_check"]
        db.refresh(review)
        assert review.citation_total == 1


class TestDocumentRevision:
    def test_stale_revision_conflicts(self, client, db, make_user, bearer):
        user = make_user(email="b47-g@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "revision": 7,
                "sections": [_section(0, "背景", "背景 [K1]。"), _section(1, "方法", "方法 [K2]。")],
            },
        )
        assert resp.status_code == 409
        body = resp.json()
        assert body["code"] == "DOCUMENT_REVISION_CONFLICT"
        assert body["detail"]["current_revision"] == 1

    def test_section_edit_bumps_document_revision(self, client, db, make_user, bearer):
        """节级保存也必须 bump 整篇版本号，否则整篇那把锁看不到节级改动。"""
        user = make_user(email="b47-h@imut.edu.cn")
        review = _make_review(db, user)

        client.put(
            f"{REVIEWS}/{review.id}/sections/0",
            headers=bearer(user),
            json={"content": "节级改的 [K1]。", "revision": 1},
        )

        detail = client.get(f"{REVIEWS}/{review.id}", headers=bearer(user)).json()
        assert detail["doc_revision"] == 2

        # 拿旧的 1 去整篇保存 → 拦下
        resp = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "revision": 1,
                "sections": [_section(0, "背景", "整篇 [K1]。"), _section(1, "方法", "方法 [K2]。")],
            },
        )
        assert resp.status_code == 409

    def test_without_revision_saves(self, client, db, make_user, bearer):
        user = make_user(email="b47-i@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={"sections": [_section(0, "背景", "背景 [K1]。"), _section(1, "方法", "方法 [K2]。")]},
        )
        assert resp.status_code == 200
        assert resp.json()["doc_revision"] == 2


class TestValidation:
    @pytest.mark.parametrize(
        ("payload", "code"),
        [
            ({"sections": []}, "REVIEW_NO_SECTIONS"),
            ({"title": "  ", "sections": [_section(0, "背景", "背景 [K1]。")]}, "REVIEW_TITLE_EMPTY"),
            ({"sections": [_section(0, " ", "正文")]}, "SECTION_HEADING_EMPTY"),
            ({"sections": [_section(0, "背景", "   ")]}, "SECTION_EMPTY"),
            ({"sections": [_section(0, "背景", "正文"), _section(0, "另一节", "正文")]}, "SECTION_DUPLICATED"),
            ({"sections": [_section(9, "背景", "正文")]}, "SECTION_NOT_FOUND"),
            (
                {"sections": [_section(0, "背景", "正文")], "timeline": [{"year": 1200, "event": "古代"}]},
                "TIMELINE_YEAR_INVALID",
            ),
        ],
    )
    def test_rejected(self, client, db, make_user, bearer, payload, code):
        user = make_user(email=f"b47-v-{code.lower()}@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.put(f"{REVIEWS}/{review.id}", headers=bearer(user), json=payload)
        assert resp.status_code in (400, 404, 422), resp.text
        assert resp.json()["code"] == code

    def test_generating_review_not_editable(self, client, db, make_user, bearer):
        user = make_user(email="b47-j@imut.edu.cn")
        review = _make_review(db, user)
        review.status = "generating"
        db.commit()

        resp = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={"sections": [_section(0, "背景", "背景 [K1]。")]},
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "REVIEW_NOT_EDITABLE"

    def test_other_users_review_404(self, client, db, make_user, bearer):
        owner = make_user(email="b47-k1@imut.edu.cn")
        other = make_user(email="b47-k2@imut.edu.cn")
        review = _make_review(db, owner)

        resp = client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(other),
            json={"sections": [_section(0, "背景", "背景 [K1]。")]},
        )
        assert resp.status_code == 404


class TestVersions:
    def test_snapshot_before_save(self, client, db, make_user, bearer):
        user = make_user(email="b47-l@imut.edu.cn")
        review = _make_review(db, user, title="原标题")

        client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "title": "新标题",
                "sections": [_section(0, "背景", "背景 [K1]。"), _section(1, "方法", "方法 [K2]。")],
            },
        )

        versions = client.get(f"{REVIEWS}/{review.id}/versions", headers=bearer(user)).json()
        assert versions["total"] == 1
        item = versions["items"][0]
        assert item["reason"] == "manual_save"
        assert item["title"] == "原标题", "快照存的是保存**之前**的标题"
        assert item["section_count"] == 2

    def test_restore_brings_back_title_and_body(self, client, db, make_user, bearer):
        user = make_user(email="b47-m@imut.edu.cn")
        review = _make_review(db, user, title="原标题")

        client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={
                "title": "改坏的标题",
                "sections": [_section(0, "背景", "改坏的正文 [K1]。")],
                "research_gaps": [],
                "timeline": [],
            },
        )
        version_id = client.get(f"{REVIEWS}/{review.id}/versions", headers=bearer(user)).json()["items"][0]["id"]

        restored = client.post(
            f"{REVIEWS}/{review.id}/versions/{version_id}/restore", headers=bearer(user)
        )
        assert restored.status_code == 200, restored.text
        detail = restored.json()

        assert detail["title"] == "原标题", "标题必须一起还原，否则只回滚了一半"
        assert len(detail["sections"]) == 2
        assert detail["sections"][0]["content"].startswith("背景一句话")
        assert detail["research_gaps"] == ["跨材料验证缺失 [K1]"]

    def test_restore_keeps_its_own_snapshot(self, client, db, make_user, bearer):
        """回滚本身也留痕 —— 回滚错了还能再回去。"""
        user = make_user(email="b47-n@imut.edu.cn")
        review = _make_review(db, user, title="原标题")

        client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={"title": "第二版", "sections": [_section(0, "背景", "第二版正文 [K1]。")]},
        )
        version_id = client.get(f"{REVIEWS}/{review.id}/versions", headers=bearer(user)).json()["items"][0]["id"]
        client.post(f"{REVIEWS}/{review.id}/versions/{version_id}/restore", headers=bearer(user))

        versions = client.get(f"{REVIEWS}/{review.id}/versions", headers=bearer(user)).json()
        reasons = [item["reason"] for item in versions["items"]]
        assert "restore" in reasons, reasons
        # 最新一版是「回滚前」的状态（第二版），不是更早的
        assert versions["items"][0]["title"] == "第二版"

    def test_unknown_version_404(self, client, db, make_user, bearer):
        user = make_user(email="b47-o@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.post(
            f"{REVIEWS}/{review.id}/versions/{uuid.uuid4()}/restore", headers=bearer(user)
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "REVIEW_VERSION_NOT_FOUND"

    def test_bump_doc_revision_after_restore(self, client, db, make_user, bearer):
        """回滚后版本号继续加一：老前端拿着旧号保存会被 409 拦下，不会覆盖回滚结果。"""
        user = make_user(email="b47-p@imut.edu.cn")
        review = _make_review(db, user)

        client.put(
            f"{REVIEWS}/{review.id}",
            headers=bearer(user),
            json={"sections": [_section(0, "背景", "一改 [K1]。")]},
        )
        version_id = client.get(f"{REVIEWS}/{review.id}/versions", headers=bearer(user)).json()["items"][0]["id"]
        restored = client.post(
            f"{REVIEWS}/{review.id}/versions/{version_id}/restore", headers=bearer(user)
        ).json()

        assert restored["doc_revision"] == 3, "1 → 保存后 2 → 回滚后 3"

    def test_keep_only_max_versions(self, client, db, make_user, bearer, monkeypatch):
        """超过上限只保留最近若干版 —— 否则每份综述的历史会无限长。"""
        from app.services import review_document

        monkeypatch.setattr(review_document, "MAX_VERSIONS", 3)
        user = make_user(email="b47-q@imut.edu.cn")
        review = _make_review(db, user)

        for index in range(5):
            client.put(
                f"{REVIEWS}/{review.id}",
                headers=bearer(user),
                json={"sections": [_section(0, "背景", f"第 {index} 次 [K1]。")]},
            )

        rows = (
            db.query(ReviewVersion)
            .filter(ReviewVersion.review_id == review.id)
            .all()
        )
        assert len(rows) == 3, "剪枝必须生效，否则表会按人×次数无限增长"

    def test_versions_are_isolated_between_reviews(self, client, db, make_user, bearer):
        """A 的综述版本不能出现在 B 的列表里，也不能被 B 回滚。"""
        user = make_user(email="b47-r@imut.edu.cn")
        first = _make_review(db, user, title="甲")
        second = _make_review(db, user, title="乙")

        client.put(
            f"{REVIEWS}/{first.id}",
            headers=bearer(user),
            json={"sections": [_section(0, "背景", "甲的正文 [K1]。")]},
        )
        version_id = client.get(f"{REVIEWS}/{first.id}/versions", headers=bearer(user)).json()["items"][0]["id"]

        assert client.get(f"{REVIEWS}/{second.id}/versions", headers=bearer(user)).json()["total"] == 0
        resp = client.post(
            f"{REVIEWS}/{second.id}/versions/{version_id}/restore", headers=bearer(user)
        )
        assert resp.status_code == 404
