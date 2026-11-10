"""论文撰写与修改（菜单 #9）测试。

重点覆盖三类容易出事的地方：
1. **权限隔离**：A 的草稿 B 拿不到，且返回 404 而非 403（不暴露存在性）。
2. **不编造数据**：无素材时 `material_level` 必须是 `no_material`，
   且 `notice` 要写明需作者补充 —— 不能让模型编的数值冒充实测结果。
3. **乐观并发**：`expected_revision` 不匹配必须 409，不能静默覆盖。

大模型调用全部用 monkeypatch 拦掉（patch `app.services.paper.extract_structured`），
不出网、不需要真实 API Key。
"""

from __future__ import annotations

import uuid

import pytest

from app.models.paper import PaperStatus, SectionKind
from app.models.user import UserRole
from app.services.llm_json import LLMJsonError


@pytest.fixture
def stub_llm(monkeypatch):
    """把 extract_structured 换成可编程的假实现。"""

    calls: list[dict] = []

    def _make(body: str = "这是生成的正文。", missing=None, has_measured=False):
        def _fake(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            calls.append(
                {"instruction": instruction, "payload": payload, "schema": schema}
            )
            data = {
                "body": body,
                "missing": missing or [],
                "has_measured_data": has_measured,
                "cited_documents": [],
            }
            return data, "stub-model-v1"

        monkeypatch.setattr("app.services.paper.extract_structured", _fake)
        return calls

    _make.calls = calls  # 便于外部取
    _make.set_error = lambda kind: monkeypatch.setattr(
        "app.services.paper.extract_structured",
        lambda **kw: (_ for _ in ()).throw(LLMJsonError("模型不可用", kind=kind)),
    )
    return _make


class TestDraftCrud:
    """草稿增删改查与预置章节。"""

    def test_create_draft_seeds_sections(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/papers",
            json={"title": "激光选区熔化孔隙率控制研究", "target_venue": "材料工程"},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["title"] == "激光选区熔化孔隙率控制研究"
        assert data["status"] == PaperStatus.drafting.value
        assert data["target_venue"] == "材料工程"
        # 正文章预置 + 参考文献章，顺序为 摘要/引言/方法/结果/讨论/结论/参考文献
        kinds = [s["section_kind"] for s in data["sections"]]
        assert kinds == [
            "abstract", "introduction", "methods", "results", "discussion", "conclusion",
            "references",
        ]
        # 新建时全部为空（引用池为空 → 参考文献章也空）
        assert all(s["char_count"] == 0 for s in data["sections"])
        assert data["total_chars"] == 0
        assert data["citation_pool"] == []

    def test_list_only_returns_own_drafts(self, client, make_user, bearer):
        alice = make_user(email="alice@imut.edu.cn", full_name="Alice")
        bob = make_user(email="bob@imut.edu.cn", full_name="Bob")

        for title in ("Alice 的论文一", "Alice 的论文二"):
            client.post("/api/v1/papers", json={"title": title}, headers=bearer(alice))
        client.post("/api/v1/papers", json={"title": "Bob 的论文"}, headers=bearer(bob))

        resp = client.get("/api/v1/papers", headers=bearer(alice))
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 2
        assert all("Alice" in item["title"] for item in body["items"])

    def test_admin_sees_all_drafts(self, client, make_user, bearer):
        member = make_user(email="m@imut.edu.cn")
        admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
        client.post("/api/v1/papers", json={"title": "会员的论文"}, headers=bearer(member))

        resp = client.get("/api/v1/papers", headers=bearer(admin))
        assert resp.status_code == 200
        assert resp.json()["total"] == 1

    def test_other_user_gets_404_not_403(self, client, make_user, bearer):
        """越权访问返回 404：不暴露「这份草稿确实存在」。"""
        alice = make_user(email="a2@imut.edu.cn")
        bob = make_user(email="b2@imut.edu.cn")
        draft_id = client.post(
            "/api/v1/papers", json={"title": "私密草稿"}, headers=bearer(alice)
        ).json()["id"]

        resp = client.get(f"/api/v1/papers/{draft_id}", headers=bearer(bob))
        assert resp.status_code == 404
        assert resp.json()["code"] == "PAPER_NOT_FOUND"

        # 连删除也不行
        assert client.delete(
            f"/api/v1/papers/{draft_id}", headers=bearer(bob)
        ).status_code == 404

    def test_update_draft_partial(self, client, make_user, bearer):
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "原标题"}, headers=bearer(user)
        ).json()["id"]

        resp = client.patch(
            f"/api/v1/papers/{draft_id}",
            json={"status": "review"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "review"
        assert data["title"] == "原标题"  # 未传的字段保持原值

    def test_delete_draft_cascades_sections(self, client, make_user, bearer, db):
        from app.models.paper import PaperSection
        from sqlalchemy import func, select

        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "待删"}, headers=bearer(user)
        ).json()["id"]
        before = db.scalar(
            select(func.count()).select_from(PaperSection).where(
                PaperSection.draft_id == uuid.UUID(draft_id)
            )
        )
        assert before == 7  # 6 个正文章 + 参考文献章

        assert client.delete(
            f"/api/v1/papers/{draft_id}", headers=bearer(user)
        ).status_code == 204

        db.expire_all()
        after = db.scalar(
            select(func.count()).select_from(PaperSection).where(
                PaperSection.draft_id == uuid.UUID(draft_id)
            )
        )
        assert after == 0


class TestSectionSave:
    """章节保存与乐观并发。"""

    def _draft_with_section(self, client, user, bearer):
        data = client.post(
            "/api/v1/papers", json={"title": "章节测试"}, headers=bearer(user)
        ).json()
        return data["id"], data["sections"][1]["id"]  # 引言

    def test_save_increments_revision(self, client, make_user, bearer):
        user = make_user()
        _, sid = self._draft_with_section(client, user, bearer)

        first = client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "第一版内容"},
            headers=bearer(user),
        )
        assert first.status_code == 200
        assert first.json()["content"] == "第一版内容"
        assert first.json()["revision"] == 2  # 新建时是 1

        second = client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "第二版内容"},
            headers=bearer(user),
        )
        assert second.json()["revision"] == 3

    def test_stale_revision_conflicts(self, client, make_user, bearer):
        """并发覆盖必须拒绝，不能静默吃掉别人的修改。"""
        user = make_user()
        _, sid = self._draft_with_section(client, user, bearer)

        # 先存一次，版本变成 2
        client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "我的修改"},
            headers=bearer(user),
        )
        # 另一个标签页拿着旧版本 1 来保存
        resp = client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "过期的修改", "expected_revision": 1},
            headers=bearer(user),
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "SECTION_REVISION_CONFLICT"
        assert resp.json()["detail"]["current_revision"] == 2

    def test_matching_revision_succeeds(self, client, make_user, bearer):
        user = make_user()
        _, sid = self._draft_with_section(client, user, bearer)

        resp = client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "正文", "expected_revision": 1},
            headers=bearer(user),
        )
        assert resp.status_code == 200

    def test_cannot_edit_others_section(self, client, make_user, bearer):
        alice = make_user(email="a3@imut.edu.cn")
        bob = make_user(email="b3@imut.edu.cn")
        _, sid = self._draft_with_section(client, alice, bearer)

        resp = client.put(
            f"/api/v1/papers/sections/{sid}",
            json={"content": "篡改"},
            headers=bearer(bob),
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "SECTION_NOT_FOUND"


class TestGenerateHonesty:
    """生成时的诚实性：不许把推演说成实测。"""

    def test_no_material_marks_no_material(self, client, make_user, bearer, stub_llm):
        """库里没有可用文献时，必须标 no_material 并提示需补数据。"""
        stub_llm(body="模型推演的一段结果分析。", missing=["需作者补充本研究实测数据"])
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "无素材论文"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/sections/generate",
            json={"section_kind": "results"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["material_level"] == "no_material"
        assert "需作者补充" in data["notice"] or "人工核实" in data["notice"]
        assert data["used_documents"] == []
        # 生成参数留痕
        assert data["section"]["generation_meta"]["model"] == "stub-model-v1"
        assert data["section"]["generation_meta"]["material_level"] == "no_material"

    def test_results_with_claimed_data_gets_warning(
        self, client, make_user, bearer, stub_llm, db
    ):
        """模型声称有实测数据时，结果章必须追加「数值来自文献摘要」的提醒。"""
        from app.models.chunk import DocumentChunk
        from app.models.document import Document, DocumentSource, DocumentVisibility

        user = make_user()
        doc = Document(
            title="激光选区熔化孔隙率研究",
            owner_id=user.id,
            source_type=DocumentSource.manual.value,
            visibility=DocumentVisibility.public.value,
            dedup_key=f"k-{uuid.uuid4()}",
            title_key=f"t-{uuid.uuid4()}",
            tags=[],
        )
        db.add(doc)
        db.flush()
        db.add(
            DocumentChunk(
                document_id=doc.id,
                owner_id=user.id,
                chunk_index=0,
                text="摘要：本研究表明激光功率 200W 时孔隙率降至 0.8%。",
                text_search="摘要",
                char_start=0,
                char_end=30,
                char_count=30,
                source="metadata",
            )
        )
        db.commit()

        stub_llm(body="孔隙率为 0.8%。", has_measured=True)
        draft_id = client.post(
            "/api/v1/papers", json={"title": "有素材论文"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/sections/generate",
            json={"section_kind": "results"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["material_level"] == "abstract_only"
        assert len(data["used_documents"]) == 1
        # 关键：不许把摘要数值说成本研究实测
        assert "文献摘要" in data["notice"] or "非本研究实测" in data["notice"]

    def test_references_not_generatable(self, client, make_user, bearer, stub_llm):
        stub_llm()
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "x"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/sections/generate",
            json={"section_kind": "references"},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "SECTION_NOT_GENERATABLE"

    def test_llm_not_configured_returns_503(self, client, make_user, bearer, stub_llm):
        """没配大模型就明确 503，不拿规则拼凑冒充模型输出。"""
        stub_llm.set_error("not_configured")
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "y"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/sections/generate",
            json={"section_kind": "abstract"},
            headers=bearer(user),
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "LLM_NOT_CONFIGURED"

    def test_empty_body_not_saved(self, client, make_user, bearer, stub_llm):
        """模型返回空正文时不能落库一段空内容冒充成功。"""
        stub_llm(body="   ")
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "z"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/sections/generate",
            json={"section_kind": "abstract"},
            headers=bearer(user),
        )
        assert resp.status_code == 502
        assert resp.json()["code"] == "LLM_EMPTY_BODY"

        # 章节仍是空的，没有半成品
        sections = client.get(
            f"/api/v1/papers/{draft_id}/sections", headers=bearer(user)
        ).json()
        abstract = next(s for s in sections if s["section_kind"] == "abstract")
        assert abstract["content"] == ""

    def test_generate_all_continues_after_one_failure(
        self, client, make_user, bearer, monkeypatch
    ):
        """单章失败不中断，其余章照常生成。"""
        state = {"n": 0}

        def _flaky(*, instruction, payload, schema, client=None, temperature=0.2,
                   allow_repair=True):
            state["n"] += 1
            if state["n"] == 2:  # 第二章（引言）失败
                raise LLMJsonError("临时故障", kind="invalid_response")
            return {
                "body": f"第 {state['n']} 章正文",
                "missing": [],
                "has_measured_data": False,
                "cited_documents": [],
            }, "stub"

        monkeypatch.setattr("app.services.paper.extract_structured", _flaky)
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "多章"}, headers=bearer(user)
        ).json()["id"]

        resp = client.post(
            f"/api/v1/papers/{draft_id}/generate-all",
            json={"include_sections": ["abstract", "introduction", "conclusion"]},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["generated"]) == 2
        assert len(data["failed"]) == 1
        assert data["failed"][0]["section_kind"] == "introduction"


class TestMetaEndpoint:
    """章节类型元信息接口。"""

    def test_section_kinds_order(self, client, make_user, bearer):
        user = make_user()
        resp = client.get("/api/v1/papers/meta/section-kinds", headers=bearer(user))
        assert resp.status_code == 200
        vals = [x["value"] for x in resp.json()["generatable"]]
        assert vals == [
            "abstract", "introduction", "methods", "results", "discussion", "conclusion",
        ]


class TestAuthRequired:
    """未登录一律 401。"""

    @pytest.mark.parametrize(
        "method,path",
        [
            ("get", "/api/v1/papers"),
            ("post", "/api/v1/papers"),
            ("get", "/api/v1/papers/meta/section-kinds"),
            ("get", f"/api/v1/papers/{uuid.uuid4()}"),
        ],
    )
    def test_requires_auth(self, client, method, path):
        resp = getattr(client, method)(path)
        assert resp.status_code == 401
