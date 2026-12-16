"""开题报告组装（P3，2026-12-16）的测试。

守四件事（验收判据里的三条 + 引用编号一致）：

1. **7 章齐全**：6 个正文 section + references；缺的章写 `missing` + hint，不是报错；
2. **不编**：没选研究方案 → 研究问题/研究方法/创新点 三章 missing；
3. **引用编号一致**：综述正文的 `[K]` 重编号为 `[n]`，`[n]` 与参考文献列表里的 `[n]` 对得上；
4. **导出 docx**：7 个标题（6 章 + 参考文献），缺章写「【待补充】」。
"""

from __future__ import annotations

import io
import uuid

import pytest

from app.core.errors import ApiError
from app.models.idea import Idea
from app.models.research import TopicPlan
from app.models.review import Review
from app.services import proposal as proposal_service

PROPOSALS = "/api/v1/proposals"


def _plan(db, owner, **overrides) -> TopicPlan:
    plan = TopicPlan(
        owner_id=owner.id,
        batch_id=uuid.uuid4(),
        seq=1,
        research_direction="数字化转型",
        title=overrides.get("title", "数字化转型对中小企业融资约束的影响研究"),
        summary=overrides.get("summary", "用 2010–2020 年 A 股上市公司面板数据检验数字化转型对融资约束的影响。"),
        dimensions=overrides.get(
            "dimensions",
            {
                "policy": {"text": "金融供给侧改革要求服务实体经济。", "source": "model_inferred", "document_id": None},
                "market": {"text": "投资者越来越重视 ESG。", "source": "model_inferred", "document_id": None},
                "pain_point": {"text": "缺乏统一的评价体系。", "source": "model_inferred", "document_id": None},
            },
        ),
        evidence=overrides.get("evidence", []),
        attributes={},
        needs_verification=True,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _idea(db, owner, **overrides) -> Idea:
    idea = Idea(
        owner_id=owner.id,
        title=overrides.get("title", "数字化转型与企业融资约束"),
        summary="一句话摘要",
        problem=overrides.get("problem", "研究问题：数字化转型是否缓解了企业融资约束？"),
        method=overrides.get("method", "研究方法：双向固定效应面板模型 + 工具变量。"),
        innovation=overrides.get("innovation", "创新点：首次把数字化转型纳入融资约束模型。"),
        feasibility="可行",
        resources="数据可得",
        risks="内生性问题",
        category=None,
        tags=[],
        tags_text="",
        related_docs=overrides.get("related_docs", []),
    )
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return idea


def _review(db, owner, *, sections=None, citations=None, title="数字化转型文献综述") -> Review:
    content = {
        "sections": sections
        if sections is not None
        else [
            {"heading": "研究背景与问题", "content": "已有研究表明数字化转型能缓解融资约束[K1]。"},
            {"heading": "主要方法路线", "content": "多数文献用面板回归[K2]。"},
        ],
        "citations": citations
        if citations is not None
        else [
            {"key": "K1", "document_id": "doc-a", "document_title": "A"},
            {"key": "K2", "document_id": "doc-b", "document_title": "B"},
        ],
    }
    review = Review(
        title=title,
        topic="数字化转型",
        status="completed",
        owner_id=owner.id,
        doc_ids=[],
        document_count=0,
        chunk_count=0,
        content=content,
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


class TestSections:
    def test_with_plan_only_has_missing_hints(self, db, make_user):
        user = make_user()
        plan = _plan(db, user)
        report = proposal_service.build_proposal(db, owner=user, topic_plan_id=str(plan.id))

        assert report.topic_plan_title == plan.title
        assert report.idea_id is None and report.review_id is None
        sections = report.sections
        assert [s["key"] for s in sections] == [
            "background",
            "review",
            "question",
            "method",
            "innovation",
            "schedule",
        ]
        by_key = {s["key"]: s for s in sections}
        assert by_key["background"]["status"] == "ok"
        assert "【政策背景】" in by_key["background"]["content"]
        assert "【市场背景】" in by_key["background"]["content"]
        assert "【痛点】" in by_key["background"]["content"]
        assert by_key["review"]["status"] == "missing"
        assert "综述" in by_key["review"]["hint"]
        for key in ("question", "method", "innovation"):
            assert by_key[key]["status"] == "missing"
            assert "方案" in by_key[key]["hint"]
        # 进度安排：missing 但带占位文本
        assert by_key["schedule"]["status"] == "missing"
        assert "待补充" in by_key["schedule"]["content"]

    def test_with_idea_fills_three(self, db, make_user):
        user = make_user()
        plan = _plan(db, user)
        idea = _idea(db, user)
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), idea_id=str(idea.id)
        )
        by_key = {s["key"]: s for s in report.sections}
        assert by_key["question"]["content"] == idea.problem
        assert by_key["method"]["content"] == idea.method
        assert by_key["innovation"]["content"] == idea.innovation
        assert by_key["question"]["status"] == "ok"

    def test_schedule_text_fills(self, db, make_user):
        user = make_user()
        plan = _plan(db, user)
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), schedule_text="第 1 学期：数据；第 2 学期：实证。"
        )
        by_key = {s["key"]: s for s in report.sections}
        assert by_key["schedule"]["status"] == "ok"
        assert by_key["schedule"]["content"] == "第 1 学期：数据；第 2 学期：实证。"

    def test_plan_without_summary_or_dimensions_is_missing(self, db, make_user):
        user = make_user()
        plan = _plan(db, user, summary="", dimensions={})
        report = proposal_service.build_proposal(db, owner=user, topic_plan_id=str(plan.id))
        by_key = {s["key"]: s for s in report.sections}
        assert by_key["background"]["status"] == "missing"

    def test_review_without_sections_is_missing(self, db, make_user):
        user = make_user()
        plan = _plan(db, user)
        review = _review(db, user, sections=[])
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), review_id=str(review.id)
        )
        by_key = {s["key"]: s for s in report.sections}
        assert by_key["review"]["status"] == "missing"
        assert "没有正文" in by_key["review"]["hint"]


class TestReferencesAndNumbering:
    def test_review_citations_numbered_and_consistent(self, db, make_user, make_document):
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        doc_b = make_document(owner=user, title="文献 B 的研究", year=2022, authors=["李四"])
        plan = _plan(db, user)
        review = _review(
            db,
            user,
            citations=[
                {"key": "K1", "document_id": str(doc_a.id), "document_title": "A"},
                {"key": "K2", "document_id": str(doc_b.id), "document_title": "B"},
            ],
        )
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), review_id=str(review.id)
        )
        by_key = {s["key"]: s for s in report.sections}
        assert by_key["review"]["status"] == "ok"
        # [K1] → [1]，[K2] → [2]
        assert "[K1]" not in by_key["review"]["content"]
        assert "[1]" in by_key["review"]["content"]
        assert "[2]" in by_key["review"]["content"]
        # 参考文献 2 条，编号 [1]/[2]，与正文一致
        assert len(report.references) == 2
        assert report.references[0]["text"].startswith("[1]")
        assert report.references[1]["text"].startswith("[2]")
        assert "文献 A 的研究" in report.references[0]["text"]

    def test_evidence_and_related_docs_are_deduped_and_appended(self, db, make_user, make_document):
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        doc_b = make_document(owner=user, title="文献 B 的研究", year=2022, authors=["李四"])
        doc_c = make_document(owner=user, title="文献 C 的研究", year=2023, authors=["王五"])
        plan = _plan(
            db,
            user,
            evidence=[
                {"document_id": str(doc_c.id), "title": "C"},
                {"document_id": str(doc_a.id), "title": "A"},
            ],
        )
        idea = _idea(db, user, related_docs=[{"document_id": str(doc_c.id)}, {"document_id": str(doc_b.id)}])
        review = _review(
            db,
            user,
            citations=[{"key": "K1", "document_id": str(doc_a.id), "document_title": "A"}],
        )
        report = proposal_service.build_proposal(
            db,
            owner=user,
            topic_plan_id=str(plan.id),
            idea_id=str(idea.id),
            review_id=str(review.id),
        )
        # 综述 A 先去重，再到 C、B（A 已存在被跳过）
        ids = [item["document_id"] for item in report.references]
        assert ids == [str(doc_a.id), str(doc_c.id), str(doc_b.id)]
        assert report.references[0]["text"].startswith("[1]")
        assert report.references[1]["text"].startswith("[2]")
        assert report.references[2]["text"].startswith("[3]")

    def test_idea_body_citations_are_renumbered_too(self, db, make_user, make_document):
        """研究方案三章里的 [K] 用 idea.related_docs 的映射重编号；查不到 doc 时用快照兜底成 [n]。"""
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        plan = _plan(db, user)
        idea = _idea(
            db,
            user,
            problem="研究问题：本文关注 X[K1]。",
            method="研究方法：用面板回归[K2]。",
            related_docs=[
                {"citation_key": "K1", "document_id": str(doc_a.id), "document_title": "文献 A 的研究"},
                {
                    "citation_key": "K2",
                    "document_id": str(uuid.uuid4()),
                    "document_title": "旧快照里的文献",
                    "authors": ["李四"],
                    "year": 2019,
                    "venue": "某刊",
                },
            ],
        )
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), idea_id=str(idea.id)
        )
        by_key = {s["key"]: s for s in report.sections}
        assert "[K1]" not in by_key["question"]["content"]
        assert "[K2]" not in by_key["method"]["content"]
        assert "[1]" in by_key["question"]["content"]
        assert "[2]" in by_key["method"]["content"]
        # 旧快照文献也进了参考文献（不丢），条目里有作者
        assert len(report.references) == 2
        assert "旧快照里的文献" in report.references[1]["text"]

    def test_references_empty_when_no_docs(self, db, make_user):
        user = make_user()
        plan = _plan(db, user)
        report = proposal_service.build_proposal(db, owner=user, topic_plan_id=str(plan.id))
        assert report.references == []

    def test_unregistered_K_kept_verbatim(self, db, make_user, make_document):
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        plan = _plan(db, user)
        review = _review(
            db,
            user,
            sections=[{"heading": "S", "content": "有据可查[K1]，也有编的[K9]。"}],
            citations=[{"key": "K1", "document_id": str(doc_a.id), "document_title": "A"}],
        )
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), review_id=str(review.id)
        )
        content = next(s["content"] for s in report.sections if s["key"] == "review")
        assert "[1]" in content
        assert "[K9]" in content  # 未登记的保留原样，不瞎编号

    def test_deleted_document_is_skipped_and_numbering_stays_continuous(self, db, make_user, make_document):
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        plan = _plan(db, user)
        # K1 → 不存在的 uuid，但 citation 快照有元数据 → 用快照拼条目（不丢文献）
        # K2 → 存在的 doc
        review = _review(
            db,
            user,
            sections=[{"heading": "S", "content": "x[K1] 与 y[K2]"}],
            citations=[
                {
                    "key": "K1",
                    "document_id": str(uuid.uuid4()),
                    "document_title": "一篇已不在库里的文献",
                    "authors": ["某作者"],
                    "year": 2020,
                    "venue": "某刊",
                },
                {"key": "K2", "document_id": str(doc_a.id), "document_title": "A"},
            ],
        )
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), review_id=str(review.id)
        )
        content = next(s["content"] for s in report.sections if s["key"] == "review")
        assert len(report.references) == 2
        assert report.references[0]["text"].startswith("[1]")
        assert "一篇已不在库里的文献" in report.references[0]["text"]
        assert "x[1]" in content and "y[2]" in content

    def test_stub_without_title_is_skipped_and_numbering_still_continuous(self, db, make_user, make_document):
        """citation 既查不到 doc 也没有标题 → 跳过（不编条目），编号不留空号。"""
        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        plan = _plan(db, user)
        review = _review(
            db,
            user,
            sections=[{"heading": "S", "content": "x[K1] 与 y[K2]"}],
            citations=[
                {"key": "K1", "document_id": str(uuid.uuid4()), "document_title": ""},
                {"key": "K2", "document_id": str(doc_a.id), "document_title": "A"},
            ],
        )
        report = proposal_service.build_proposal(
            db, owner=user, topic_plan_id=str(plan.id), review_id=str(review.id)
        )
        content = next(s["content"] for s in report.sections if s["key"] == "review")
        assert len(report.references) == 1
        assert report.references[0]["text"].startswith("[1]")
        # K1 没有对应条目 → 保留 [K1] 原样（不发空号）；K2 拿到 [1]
        assert "[K1]" in content
        assert "y[1]" in content


class TestCollapseMarkers:
    def test_adjacent_same_collapsed(self):
        from app.services.proposal import _collapse_adjacent_markers

        assert _collapse_adjacent_markers("文本[1][1]。") == "文本[1]。"
        assert _collapse_adjacent_markers("a[1] [1]b") == "a[1]b"
        assert _collapse_adjacent_markers("a[1][2][2]b") == "a[1][2]b"
        assert _collapse_adjacent_markers("a[1]b[1]c") == "a[1]b[1]c"  # 不相邻不合并
        assert _collapse_adjacent_markers("") == ""


class TestDocx:
    def test_docx_has_seven_headings_and_placeholder(self, db, make_user):
        from docx import Document as DocxDocument

        user = make_user()
        plan = _plan(db, user)
        report = proposal_service.build_proposal(db, owner=user, topic_plan_id=str(plan.id))
        data = proposal_service.to_docx(report)
        parsed = DocxDocument(io.BytesIO(data))
        headings = [p.text for p in parsed.paragraphs if p.style.name.startswith("Heading 1")]
        assert headings == ["研究背景", "文献综述", "研究问题", "研究方法", "创新点", "进度安排", "参考文献"]
        text = "\n".join(p.text for p in parsed.paragraphs)
        assert "【待补充】" in text
        assert "文献综述" in text

    def test_docx_has_no_placeholder_when_everything_present(self, db, make_user, make_document):
        from docx import Document as DocxDocument

        user = make_user()
        doc_a = make_document(owner=user, title="文献 A 的研究", year=2021, authors=["张三"])
        plan = _plan(db, user)
        idea = _idea(db, user)
        review = _review(db, user, citations=[{"key": "K1", "document_id": str(doc_a.id), "document_title": "A"}])
        report = proposal_service.build_proposal(
            db,
            owner=user,
            topic_plan_id=str(plan.id),
            idea_id=str(idea.id),
            review_id=str(review.id),
            schedule_text="第 1 学期：数据收集；第 2 学期：实证分析。",
        )
        data = proposal_service.to_docx(report)
        parsed = DocxDocument(io.BytesIO(data))
        text = "\n".join(p.text for p in parsed.paragraphs)
        assert "【待补充】" not in text
        assert "[1]" in text  # 参考文献条目带编号


class TestApi:
    def test_create_list_delete_export(self, client, db, make_user, bearer, make_document):
        user = make_user()
        plan = _plan(db, user)
        idea = _idea(db, user)

        resp = client.post(
            PROPOSALS,
            json={"topic_plan_id": str(plan.id), "idea_id": str(idea.id)},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["section_count"] == 6
        assert body["topic_plan_title"] == plan.title
        assert body["idea_title"] == idea.title
        assert body["missing_count"] >= 2  # review + schedule

        report_id = body["id"]
        listed = client.get(PROPOSALS, headers=bearer(user))
        assert listed.status_code == 200
        assert any(item["id"] == report_id for item in listed.json())

        exported = client.get(f"{PROPOSALS}/{report_id}/export", headers=bearer(user))
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )

        deleted = client.delete(f"{PROPOSALS}/{report_id}", headers=bearer(user))
        assert deleted.status_code == 204
        assert client.get(f"{PROPOSALS}/{report_id}", headers=bearer(user)).status_code == 404

    def test_unknown_topic_plan_is_404(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            PROPOSALS, json={"topic_plan_id": str(uuid.uuid4())}, headers=bearer(user)
        )
        assert resp.status_code == 404

    def test_other_users_report_is_404(self, client, db, make_user, bearer):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        plan = _plan(db, owner)
        created = client.post(
            PROPOSALS, json={"topic_plan_id": str(plan.id)}, headers=bearer(owner)
        )
        report_id = created.json()["id"]
        assert client.get(f"{PROPOSALS}/{report_id}", headers=bearer(other)).status_code == 404
        assert client.delete(f"{PROPOSALS}/{report_id}", headers=bearer(other)).status_code == 404

    def test_other_users_topic_plan_is_404(self, client, db, make_user, bearer):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        plan = _plan(db, owner)
        resp = client.post(
            PROPOSALS, json={"topic_plan_id": str(plan.id)}, headers=bearer(other)
        )
        assert resp.status_code == 404
