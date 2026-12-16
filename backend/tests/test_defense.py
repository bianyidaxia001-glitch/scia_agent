"""答辩模拟（P2，2026-12-16）的测试。

守三件事（验收判据里的三条）：

1. **15 条 + 每条 3 个要点**：模型返回的 JSON 经归一化后是这个形状（坏条目丢弃，不编）；
2. **空内容不花模型调用**：空草稿 → 422 `NO_CONTENT`；没有正文就没什么可问的；
3. **可切待办、可导 Markdown**：`todo` 往返、导出带「【待办】」与「不替代真实答辩」。
"""

from __future__ import annotations

import uuid

import pytest

from app.core.errors import ApiError
from app.models.defense import DEFENSE_READY, DefenseSet
from app.models.review import Review
from app.services import defense as defense_service

DEFENSE = "/api/v1/defense-sets"
PAPERS = "/api/v1/papers"


def _questions(count: int = 15) -> dict:
    return {
        "questions": [
            {
                "question": f"第{index}个问题：你这个结论站得住吗？",
                "why_asked": f"考第{index}个点的依据",
                "answer_points": ["要点 A", "要点 B", "要点 C"],
                "risk_level": "high" if index % 3 == 0 else "medium",
            }
            for index in range(1, count + 1)
        ]
    }


def _fake_chat(payload: dict, capture: dict | None = None):
    def _chat(*, system: str, user: str, **kwargs):
        if capture is not None:
            capture["user"] = user
            capture["system"] = system
        return payload, "stub-model"

    return _chat


def _draft_with_content(client, user, bearer, content: str = "本文用 300 家上市公司面板数据做双重差分。") -> str:
    """建一篇草稿并给「引言」填正文；返回 draft_id。"""
    data = client.post(PAPERS, json={"title": "答辩测试论文"}, headers=bearer(user)).json()
    draft_id = data["id"]
    section_id = data["sections"][1]["id"]  # 引言
    saved = client.put(
        f"{PAPERS}/sections/{section_id}", json={"content": content}, headers=bearer(user)
    )
    assert saved.status_code == 200, saved.text
    return draft_id


def _review_with_content(db, owner, content: str = "综述正文：数字化转型的研究进展。") -> Review:
    review = Review(
        title="数字化转型综述",
        topic="数字化转型",
        status="completed",
        owner_id=owner.id,
        doc_ids=[],
        document_count=0,
        chunk_count=0,
        content={"sections": [{"heading": "研究进展", "content": content}]},
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


class TestNormalizeConcepts:
    def test_trims_dedupes_and_caps(self):
        raw = ["  创新点 ", "创新点", "", "   ", "方法", "数据", "样本", "结论", "额外"]
        assert defense_service.normalize_concepts(raw) == ["创新点", "方法", "数据", "样本", "结论"]

    def test_caps_length(self):
        long = "长" * 80
        assert defense_service.normalize_concepts([long]) == ["长" * 40]

    def test_none_gives_empty(self):
        assert defense_service.normalize_concepts(None) == []


class TestNormalizeQuestions:
    def test_shape_and_order(self):
        result = defense_service.normalize_questions(_questions(15))
        assert len(result) == 15
        # 高风险排前（稳定排序）
        risks = [item["risk_level"] for item in result]
        assert risks[0] == "high"
        assert risks == sorted(risks, key=lambda r: {"high": 0, "medium": 1, "low": 2}[r])
        first = result[0]
        assert set(first) == {"question", "why_asked", "answer_points", "risk_level", "todo"}
        assert first["todo"] is False
        assert len(first["answer_points"]) == 3

    def test_caps_at_fifteen(self):
        assert len(defense_service.normalize_questions(_questions(20))) == 15

    def test_drops_entries_without_question(self):
        payload = {"questions": [{"question": "  "}, {"why_asked": "x"}, "not a dict", {"question": "有效问题"}]}
        result = defense_service.normalize_questions(payload)
        assert [item["question"] for item in result] == ["有效问题"]

    def test_unknown_risk_falls_back_to_medium(self):
        result = defense_service.normalize_questions(
            {"questions": [{"question": "q", "risk_level": "critical"}]}
        )
        assert result[0]["risk_level"] == "medium"

    def test_points_string_or_missing_become_empty(self):
        result = defense_service.normalize_questions(
            {"questions": [{"question": "q", "answer_points": "不是列表"}, {"question": "q2"}]}
        )
        assert result[0]["answer_points"] == []
        assert result[1]["answer_points"] == []

    def test_points_deduped_and_capped(self):
        pts = ["a", "a", "b", "c", "d", "e", "f"]
        result = defense_service.normalize_questions(
            {"questions": [{"question": "q", "answer_points": pts}]}
        )
        assert result[0]["answer_points"] == ["a", "b", "c", "d", "e"]

    def test_garbage_payload_returns_empty(self):
        assert defense_service.normalize_questions({"nope": 1}) == []
        assert defense_service.normalize_questions(None) == []
        assert defense_service.normalize_questions([]) == []
        assert defense_service.normalize_questions("text") == []


class TestCreate:
    def test_paper_with_content_creates_generating_set(self, db, make_user, monkeypatch):
        user = make_user()
        # 用 API 建草稿 + 存章节，再查回 db 里的 user 对象
        # 这里直接走服务层需要一个真实 PaperDraft，用 API 太绕 —— 改为构造
        from app.models.paper import PaperDraft, PaperSection

        draft = PaperDraft(owner_id=user.id, title="测试论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind="introduction",
                title="引言",
                order_index=0,
                content="本文研究了 X 对 Y 的影响，基于 300 家上市公司 2010-2020 年的面板数据。",
            )
        )
        db.commit()

        created = defense_service.create_defense_set(
            db, owner=user, source_type="paper", source_id=str(draft.id), concepts=["创新点", "创新点"]
        )
        assert created.status == "generating"
        assert created.concepts == ["创新点"]
        assert created.source_type == "paper"
        assert "测试论文" in created.title

    def test_empty_paper_is_422(self, db, make_user):
        from app.models.paper import PaperDraft

        user = make_user()
        draft = PaperDraft(owner_id=user.id, title="空论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)

        with pytest.raises(ApiError) as exc:
            defense_service.create_defense_set(
                db, owner=user, source_type="paper", source_id=str(draft.id)
            )
        assert exc.value.code == "NO_CONTENT"
        assert exc.value.status_code == 422

    def test_unknown_source_type_is_422(self, db, make_user):
        user = make_user()
        with pytest.raises(ApiError) as exc:
            defense_service.create_defense_set(
                db, owner=user, source_type="slide", source_id=str(uuid.uuid4())
            )
        assert exc.value.code == "UNKNOWN_SOURCE"

    def test_other_users_paper_is_404(self, db, make_user):
        from app.models.paper import PaperDraft

        owner = make_user(email="o@imut.edu.cn")
        other = make_user(email="x@imut.edu.cn")
        draft = PaperDraft(owner_id=owner.id, title="别人的论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)

        with pytest.raises(ApiError) as exc:
            defense_service.create_defense_set(
                db, owner=other, source_type="paper", source_id=str(draft.id)
            )
        assert exc.value.status_code == 404


class TestFill:
    def _make(self, db, make_user):
        from app.models.paper import PaperDraft, PaperSection

        user = make_user()
        draft = PaperDraft(owner_id=user.id, title="测试论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind="methods",
                title="方法",
                order_index=0,
                content="采用双重差分模型，样本为 2010-2020 年 A 股上市公司。",
            )
        )
        db.commit()
        created = defense_service.create_defense_set(
            db, owner=user, source_type="paper", source_id=str(draft.id), concepts=["识别策略"]
        )
        return created

    def test_fill_ready_with_15(self, db, make_user, monkeypatch):
        created = self._make(db, make_user)
        capture: dict = {}
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(15), capture))
        filled = defense_service.fill_defense(db, created)

        assert filled.status == DEFENSE_READY
        assert filled.model == "stub-model"
        assert len(filled.questions) == 15
        assert all(len(q["answer_points"]) == 3 for q in filled.questions)
        assert "识别策略" in capture["user"]
        assert "双重差分模型" in capture["user"]

    def test_fill_llm_error_marks_failed(self, db, make_user, monkeypatch):
        from app.services.llm import LLMError

        created = self._make(db, make_user)

        def _fail(*args, **kwargs):
            raise LLMError("连接超时", kind="network")

        monkeypatch.setattr("app.services.defense.chat_json", _fail)
        with pytest.raises(ApiError) as exc:
            defense_service.fill_defense(db, created)
        assert exc.value.code == "LLM_FAILED"
        db.refresh(created)
        assert created.status == "failed"
        assert "连接超时" in (created.error or "")

    def test_fill_empty_result_marks_failed(self, db, make_user, monkeypatch):
        created = self._make(db, make_user)
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat({"questions": []}))
        with pytest.raises(ApiError) as exc:
            defense_service.fill_defense(db, created)
        assert exc.value.code == "EMPTY_RESULT"
        db.refresh(created)
        assert created.status == "failed"


class TestUpdateQuestion:
    def _ready(self, db, make_user, monkeypatch):
        from app.models.paper import PaperDraft, PaperSection

        user = make_user()
        draft = PaperDraft(owner_id=user.id, title="论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind="introduction",
                title="引言",
                order_index=0,
                content="这里有正文。",
            )
        )
        db.commit()
        created = defense_service.create_defense_set(
            db, owner=user, source_type="paper", source_id=str(draft.id)
        )
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(3)))
        return defense_service.fill_defense(db, created)

    def test_toggle_todo(self, db, make_user, monkeypatch):
        s = self._ready(db, make_user, monkeypatch)
        assert s.questions[0]["todo"] is False
        s = defense_service.update_question(db, s, index=0, todo=True)
        assert s.questions[0]["todo"] is True
        assert s.questions[1]["todo"] is False
        s = defense_service.update_question(db, s, index=0, todo=False)
        assert s.questions[0]["todo"] is False

    def test_out_of_range_404(self, db, make_user, monkeypatch):
        s = self._ready(db, make_user, monkeypatch)
        with pytest.raises(ApiError) as exc:
            defense_service.update_question(db, s, index=99, todo=True)
        assert exc.value.status_code == 404


class TestMarkdown:
    def test_markdown_has_disclaimer_and_todo_marker(self, db, make_user, monkeypatch):
        from app.models.paper import PaperDraft, PaperSection

        user = make_user()
        draft = PaperDraft(owner_id=user.id, title="论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind="introduction",
                title="引言",
                order_index=0,
                content="这里有正文。",
            )
        )
        db.commit()
        s = defense_service.create_defense_set(
            db, owner=user, source_type="paper", source_id=str(draft.id)
        )
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(3)))
        s = defense_service.fill_defense(db, s)
        s = defense_service.update_question(db, s, index=0, todo=True)

        md = defense_service.to_markdown(s)
        assert "不替代真实答辩" in md
        assert "【待办】" in md
        assert "答案要点" in md
        assert md.count("## ") == 3


class TestApi:
    def test_create_list_patch_export_delete(self, client, make_user, bearer, monkeypatch):
        user = make_user()
        draft_id = _draft_with_content(client, user, bearer)
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(15)))

        resp = client.post(
            DEFENSE,
            json={"source_type": "paper", "source_id": draft_id, "concepts": ["创新点"]},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["status"] == "ready"
        assert body["question_count"] == 15
        assert body["todo_count"] == 0
        assert body["concepts"] == ["创新点"]
        assert body["questions"][0]["answer_points"]

        set_id = body["id"]
        listed = client.get(DEFENSE, headers=bearer(user))
        assert listed.status_code == 200
        assert any(item["id"] == set_id for item in listed.json())

        patched = client.patch(
            f"{DEFENSE}/{set_id}/questions/0", json={"todo": True}, headers=bearer(user)
        )
        assert patched.status_code == 200
        assert patched.json()["todo_count"] == 1
        assert patched.json()["questions"][0]["todo"] is True

        exported = client.get(f"{DEFENSE}/{set_id}/export", headers=bearer(user))
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("text/markdown")
        assert "不替代真实答辩" in exported.text

        deleted = client.delete(f"{DEFENSE}/{set_id}", headers=bearer(user))
        assert deleted.status_code == 204
        assert client.get(f"{DEFENSE}/{set_id}", headers=bearer(user)).status_code == 404

    def test_empty_draft_is_422(self, client, make_user, bearer):
        user = make_user()
        data = client.post(PAPERS, json={"title": "空论文"}, headers=bearer(user)).json()
        resp = client.post(
            DEFENSE,
            json={"source_type": "paper", "source_id": data["id"]},
            headers=bearer(user),
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "NO_CONTENT"

    def test_other_users_set_is_404(self, client, db, make_user, bearer, monkeypatch):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        draft_id = _draft_with_content(client, owner, bearer)
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(3)))
        created = client.post(
            DEFENSE,
            json={"source_type": "paper", "source_id": draft_id},
            headers=bearer(owner),
        )
        set_id = created.json()["id"]
        assert client.get(f"{DEFENSE}/{set_id}", headers=bearer(other)).status_code == 404
        assert client.delete(f"{DEFENSE}/{set_id}", headers=bearer(other)).status_code == 404

    def test_review_as_source(self, client, db, make_user, bearer, monkeypatch):
        user = make_user()
        review = _review_with_content(db, user)
        monkeypatch.setattr("app.services.defense.chat_json", _fake_chat(_questions(3)))
        resp = client.post(
            DEFENSE,
            json={"source_type": "review", "source_id": str(review.id)},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["source_type"] == "review"
        assert body["question_count"] == 3
        assert body["source_title"] == "数字化转型综述"

    def test_export_before_ready_is_409(self, client, db, make_user, bearer):
        from app.models.paper import PaperDraft, PaperSection

        user = make_user()
        draft = PaperDraft(owner_id=user.id, title="论文", status="drafting")
        db.add(draft)
        db.commit()
        db.refresh(draft)
        db.add(
            PaperSection(
                draft_id=draft.id,
                section_kind="introduction",
                title="引言",
                order_index=0,
                content="有正文",
            )
        )
        db.commit()
        created = defense_service.create_defense_set(
            db, owner=user, source_type="paper", source_id=str(draft.id)
        )
        resp = client.get(f"{DEFENSE}/{created.id}/export", headers=bearer(user))
        assert resp.status_code == 409


def test_model_default_status():
    """列的默认值是 ready（未 flush 时 ORM 属性是 None，所以查列定义）。"""
    column = DefenseSet.__table__.c.status
    assert column.default is not None and column.default.arg == DEFENSE_READY
