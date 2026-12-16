"""组会一页纸（P6，2026-12-16）的测试。

守五件事：

1. **窗口边界**：7 天内 / 30 天内分别算 —— 8 天前的记录只在 30 天里出现；
2. **只统计自己的**：别人的笔记 / 生成不计入；
3. **「读」的口径**：按「有笔记或标注的文献」去重（同一篇两条笔记 = 1 篇）；
4. **纯文本**：`text` 含各块数字，`note` 写明「读」怎么算；空窗口 → `empty=true`；
5. **纯查询**：调用前后各表行数不变；400/422 参数校验；401 未登录。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models.annotation import DocumentAnnotation
from app.models.defense import DefenseSet
from app.models.experiment import ExperimentRecord
from app.models.idea import Idea
from app.models.matrix import DocMatrix
from app.models.note import DocumentNote
from app.models.paper import PaperDraft
from app.models.proposal import ProposalReport
from app.models.research import TopicPlan
from app.models.review import Review

WEEKLY = "/api/v1/me/activity/weekly"


def _days_ago(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _note(db, owner, doc, *, days_ago: float = 0, title: str = "笔记", content: str = "内容"):
    row = DocumentNote(
        document_id=doc.id,
        owner_id=owner.id,
        title=title,
        content=content,
        citations=[],
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _annotation(db, owner, doc, *, days_ago: float = 0):
    row = DocumentAnnotation(
        document_id=doc.id,
        owner_id=owner.id,
        page=1,
        kind="highlight",
        color="yellow",
        rects=[{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.05}],
        text="选中原文",
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _review(db, owner, *, days_ago: float = 0):
    row = Review(
        title="回归测试综述",
        topic="t",
        status="completed",
        owner_id=owner.id,
        doc_ids=[],
        document_count=0,
        chunk_count=0,
        content={},
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _topic(db, owner, *, days_ago: float = 0):
    row = TopicPlan(
        owner_id=owner.id,
        batch_id=uuid.uuid4(),
        seq=1,
        research_direction="d",
        title="选题",
        summary="",
        dimensions={},
        evidence=[],
        attributes={},
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _idea(db, owner, *, days_ago: float = 0):
    row = Idea(
        owner_id=owner.id,
        title="方案",
        category=None,
        tags=[],
        tags_text="",
        related_docs=[],
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _paper(db, owner, *, days_ago: float = 0):
    row = PaperDraft(
        owner_id=owner.id,
        title="草稿",
        status="drafting",
        citation_pool=[],
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _matrix(db, owner, *, days_ago: float = 0):
    row = DocMatrix(
        owner_id=owner.id,
        title="矩阵",
        doc_count=0,
        dimensions=[],
        rows=[],
        status="ready",
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _defense(db, owner, *, days_ago: float = 0):
    row = DefenseSet(
        owner_id=owner.id,
        source_type="paper",
        source_id="x",
        source_title="t",
        title="答辩",
        questions=[],
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _proposal(db, owner, *, days_ago: float = 0):
    row = ProposalReport(
        owner_id=owner.id,
        title="开题",
        topic_plan_id="t",
        topic_plan_title="t",
        sections=[],
        references=[],
        created_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _experiment(db, owner, *, status: str = "planning", days_ago: float = 0):
    row = ExperimentRecord(
        owner_id=owner.id,
        title="实验",
        status=status,
        conditions={},
        metrics=[],
        created_at=_days_ago(days_ago),
        updated_at=_days_ago(days_ago),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class TestWindow:
    def test_counts_inside_window_only(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc1 = make_document(owner=user, title="文献一")
        doc2 = make_document(owner=user, title="文献二")

        _note(db, user, doc1, days_ago=1)
        _note(db, user, doc1, days_ago=3)
        _note(db, user, doc2, days_ago=10)  # 只在 30 天窗口里
        _review(db, user, days_ago=2)
        _review(db, user, days_ago=20)  # 只在 30 天窗口里
        _experiment(db, user, status="finished", days_ago=1)
        _experiment(db, user, status="planning", days_ago=20)  # 只在 30 天窗口里

        seven = client.get(WEEKLY, params={"days": 7}, headers=bearer(user)).json()
        assert seven["reading"]["documents"] == 1
        assert seven["reading"]["notes"] == 2
        assert seven["generated"]["reviews"] == 1
        assert seven["experiments"]["touched"] == 1
        assert seven["experiments"]["by_status"]["finished"] == 1

        thirty = client.get(WEEKLY, params={"days": 30}, headers=bearer(user)).json()
        assert thirty["reading"]["documents"] == 2
        assert thirty["reading"]["notes"] == 3
        assert thirty["generated"]["reviews"] == 2
        assert thirty["experiments"]["touched"] == 2
        assert thirty["experiments"]["by_status"]["planning"] == 1

    def test_read_counts_distinct_documents_across_notes_and_annotations(
        self, client, db, make_user, bearer, make_document
    ):
        """同一篇的两条笔记 + 一条标注 = 1 篇（不是 3 篇）。"""
        user = make_user()
        doc = make_document(owner=user, title="文献")
        _note(db, user, doc, days_ago=1)
        _note(db, user, doc, days_ago=1)
        _annotation(db, user, doc, days_ago=1)

        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert body["reading"]["documents"] == 1
        assert body["reading"]["notes"] == 2
        assert body["reading"]["annotations"] == 1

    def test_all_generated_kinds_counted(self, client, db, make_user, bearer):
        user = make_user()
        _review(db, user, days_ago=1)
        _topic(db, user, days_ago=1)
        _idea(db, user, days_ago=1)
        _paper(db, user, days_ago=1)
        _matrix(db, user, days_ago=1)
        _defense(db, user, days_ago=1)
        _proposal(db, user, days_ago=1)

        generated = client.get(WEEKLY, headers=bearer(user)).json()["generated"]
        assert generated == {
            "reviews": 1,
            "topic_plans": 1,
            "ideas": 1,
            "paper_drafts": 1,
            "doc_matrices": 1,
            "defense_sets": 1,
            "proposal_reports": 1,
        }

    def test_only_mine_counted(self, client, db, make_user, bearer, make_document):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        doc = make_document(owner=owner, title="别人的文献")
        _note(db, owner, doc, days_ago=1)
        _review(db, owner, days_ago=1)
        _experiment(db, owner, days_ago=1)

        body = client.get(WEEKLY, headers=bearer(other)).json()
        assert body["reading"]["documents"] == 0
        assert body["reading"]["notes"] == 0
        assert body["generated"]["reviews"] == 0
        assert body["experiments"]["touched"] == 0
        assert body["empty"] is True

    def test_documents_added_counts_own_not_deleted(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc = make_document(owner=user, title="新入库")
        doc.created_at = _days_ago(1)
        db.commit()
        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert body["documents_added"] == 1


class TestText:
    def test_text_has_all_blocks_and_note(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc = make_document(owner=user, title="文献")
        _note(db, user, doc, days_ago=1)
        _review(db, user, days_ago=1)
        _experiment(db, user, status="running", days_ago=1)

        body = client.get(WEEKLY, headers=bearer(user)).json()
        text = body["text"]
        assert "组会一页纸 · 近 7 天" in text
        assert "读：1 篇有笔记或标注" in text
        assert "记：1 条笔记，0 条标注" in text
        assert "生成：综述 1 份" in text
        assert "实验：1 个有更新（进行中 1）" in text
        assert "新入库：" in text
        # 「读」的口径必须写明
        assert "按窗口内留下笔记或标注的文献算" in body["note"]
        assert "不记录「打开过」" in body["note"]

    def test_empty_window_text_says_zero_and_empty_flag(self, client, db, make_user, bearer):
        user = make_user()
        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert body["empty"] is True
        assert body["reading"] == {"documents": 0, "notes": 0, "annotations": 0}
        assert "读：0 篇" in body["text"]
        assert "生成：无" in body["text"]
        assert "实验：无更新" in body["text"]

    def test_generated_text_lists_only_non_zero(self, client, db, make_user, bearer):
        user = make_user()
        _defense(db, user, days_ago=1)
        _proposal(db, user, days_ago=1)
        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert "答辩模拟 1 份" in body["text"]
        assert "开题报告 1 份" in body["text"]
        assert "综述" not in body["text"]

    def test_experiments_text_breaks_down_statuses(self, client, db, make_user, bearer):
        user = make_user()
        _experiment(db, user, status="planning", days_ago=1)
        _experiment(db, user, status="finished", days_ago=1)
        _experiment(db, user, status="finished", days_ago=1)
        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert "实验：3 个有更新" in body["text"]
        assert "计划中 1" in body["text"]
        assert "已完成 2" in body["text"]


class TestParams:
    def test_bounds_validated(self, client, make_user, bearer):
        user = make_user()
        assert client.get(WEEKLY, params={"days": 0}, headers=bearer(user)).status_code == 422
        assert client.get(WEEKLY, params={"days": 91}, headers=bearer(user)).status_code == 422
        assert client.get(WEEKLY, params={"days": 1}, headers=bearer(user)).status_code == 200

    def test_requires_login(self, client):
        assert client.get(WEEKLY).status_code == 401

    def test_response_shape(self, client, make_user, bearer):
        user = make_user()
        body = client.get(WEEKLY, headers=bearer(user)).json()
        assert set(body) == {
            "days",
            "since",
            "until",
            "reading",
            "documents_added",
            "generated",
            "experiments",
            "empty",
            "text",
            "note",
        }
        assert body["days"] == 7
        assert len(body["since"]) == 5 and body["since"][2] == "-"


class TestPureQuery:
    def test_does_not_mutate(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc = make_document(owner=user, title="文献")
        _note(db, user, doc, days_ago=1)
        _review(db, user, days_ago=1)

        before = (db.query(Note := DocumentNote).count(), db.query(Review).count())
        client.get(WEEKLY, headers=bearer(user))
        client.get(WEEKLY, params={"days": 30}, headers=bearer(user))
        after = (db.query(Note).count(), db.query(Review).count())
        assert before == after
