"""引用池 / 按首次出现重编号 / 参考文献只读（C04 后端）。

重点是**重编号算法** —— 它同时改正文、改池顺序、改参考文献章，是最容易
写出 off-by-one 与「静默改坏论文」的地方。这里把算法当纯逻辑测，
不从端点绕，出问题时能立刻定位是算法错还是路由错。

端点层只验三件事：能不能通、权限对不对、错误码对不对。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.paper import PaperSection, SectionKind
from app.services import paper as paper_service


# --------------------------------------------------------------------------
# 算法层：直接构造 PaperSection，不经数据库
# --------------------------------------------------------------------------


def _mk_section(order_index: int, content: str, kind: str = "introduction") -> PaperSection:
    """造一个未入库的章节对象，只用于喂算法。"""
    return PaperSection(
        id=uuid.uuid4(),
        draft_id=uuid.uuid4(),
        section_kind=kind,
        title=kind,
        order_index=order_index,
        content=content,
        revision=1,
        generation_meta={},
    )


def _pool(size: int) -> list[dict]:
    return [
        {"document_id": f"doc-{i}", "cite_key": f"Key{i}", "formatted": f"第 {i} 篇文献"}
        for i in range(1, size + 1)
    ]


class _FakeDraft:
    """算法只用到 `citation_pool` 与 `id`，不碰 ORM 关系。"""

    def __init__(self, pool: list[dict]) -> None:
        self.id = uuid.uuid4()
        self.citation_pool = pool


@pytest.fixture
def rename_harness(monkeypatch):
    """把 get_sections / refresh_references_section / commit 都换成内存版。

    这样能纯逻辑地测 renumber_citations，不必建库建草稿。
    """

    def _install(sections: list[PaperSection], pool: list[dict]):
        draft = _FakeDraft(pool)
        refs = _mk_section(99, "", kind="references")
        all_sections = list(sections) + [refs]

        monkeypatch.setattr(
            paper_service,
            "get_sections",
            lambda db, draft_id: sorted(all_sections, key=lambda s: s.order_index),
        )

        def _refresh(db, target_draft, new_pool):
            refs.content = paper_service.render_references(new_pool)
            refs.revision += 1
            return refs

        monkeypatch.setattr(paper_service, "refresh_references_section", _refresh)
        monkeypatch.setattr(paper_service, "Session", type("S", (), {}), raising=False)
        # db.commit / db.refresh 是传入对象的方法，用假 db 顶掉
        fake_db = type("DB", (), {"commit": lambda self: None, "refresh": lambda self, o: None})()
        return draft, fake_db, refs

    return _install


class TestRenumber:
    def test_follows_first_appearance(self, rename_harness):
        """章 1 是 [3][1]，章 2 是 [2][1] → 映射 3→1, 1→2, 2→3。"""
        s1 = _mk_section(0, "先引 [3] 再引 [1]")
        s2 = _mk_section(1, "[2] 与 [1]")
        draft, db, _ = rename_harness([s1, s2], _pool(3))

        paper_service.renumber_citations(db, draft)

        assert s1.content == "先引 [1] 再引 [2]"
        assert s2.content == "[3] 与 [2]"

    def test_respects_order_index(self, rename_harness):
        """章节顺序按 order_index，不按列表顺序。

        `later` 的 order_index=5、`earlier` 的 order_index=0，但它们在传入列表里
        是反的。算法应当以 order_index 为准：order_index 小的先被遍历，所以
        它里面的 [1] 先出现、拿到新号 1。
        """
        later = _mk_section(5, "[1]")
        earlier = _mk_section(0, "[2]")
        draft, db, _ = rename_harness([later, earlier], _pool(2))

        paper_service.renumber_citations(db, draft)

        # earlier(order=0) 里的 [2] 先出现 → 新号 1；later 里的 [1] → 新号 2
        assert earlier.content == "[1]"
        assert later.content == "[2]"

    def test_duplicate_mark_keeps_first_slot(self, rename_harness):
        """同一编号重复出现不占新号。"""
        s1 = _mk_section(0, "[2] 甲 [2] 乙 [1]")
        draft, db, _ = rename_harness([s1], _pool(2))

        paper_service.renumber_citations(db, draft)

        # 2→1, 1→2：两处 [2] 都变 [1]，[1] 变 [2]
        assert s1.content == "[1] 甲 [1] 乙 [2]"

    def test_dangling_reports_without_touching_text(self, rename_harness):
        """正文有 [5] 但池只有 2 篇：保留原样并报警告。"""
        s1 = _mk_section(0, "[1] 然后 [5]")
        draft, db, _ = rename_harness([s1], _pool(2))

        result = paper_service.renumber_citations(db, draft)

        assert "[5]" in s1.content          # 未被改写
        assert "[1]" in s1.content          # 其余仍按规则重排
        assert any("[5]" in w for w in result["warnings"])

    def test_dangling_freezes_pool_order(self, rename_harness):
        """有 dangling 时池顺序完全不动 —— 编号体系已不可靠。"""
        s1 = _mk_section(0, "[2] [9]")
        draft, db, _ = rename_harness([s1], _pool(3))
        original = [item["document_id"] for item in draft.citation_pool]

        paper_service.renumber_citations(db, draft)

        assert [item["document_id"] for item in draft.citation_pool] == original

    def test_orphans_keep_pool_tail(self, rename_harness):
        """池 3 篇、正文只引 [2]：orphans 报另外两篇，池重排后被引用的排第一。"""
        s1 = _mk_section(0, "[2]")
        draft, db, _ = rename_harness([s1], _pool(3))

        result = paper_service.renumber_citations(db, draft)

        assert result["citations"] == 1
        assert len(result["orphans"]) == 2
        # 被引用的 doc-2 被排到池首
        assert draft.citation_pool[0]["document_id"] == "doc-2"
        # 未引用的两篇保持原相对顺序
        assert [item["document_id"] for item in draft.citation_pool[1:]] == ["doc-1", "doc-3"]

    def test_skips_references_section(self, rename_harness):
        """参考文献章不参与重编号算法。

        注意它会被 `refresh_references_section` 按池重渲染（这是对的），
        所以不能断言「内容不变」；要断言的是：它不算正文、不产生 changed_sections。
        """
        s1 = _mk_section(0, "[1]")
        draft, db, refs = rename_harness([s1], _pool(2))
        refs.content = "[9] 不该被当正文重排"

        result = paper_service.renumber_citations(db, draft)

        assert str(refs.id) not in result["changed_sections"]
        # 重渲染后是池的编号，不是原正文里的 [9]
        assert refs.content == "[1] 第 1 篇文献\n[2] 第 2 篇文献"
        assert "[9]" not in refs.content

    def test_only_bumps_changed_revisions(self, rename_harness):
        """没改动的章 revision 保持 1。"""
        changed = _mk_section(0, "[2]")
        untouched = _mk_section(1, "这章没有引用标记")
        draft, db, _ = rename_harness([changed, untouched], _pool(2))

        paper_service.renumber_citations(db, draft)

        assert changed.revision == 2
        assert untouched.revision == 1

    def test_empty_pool_and_no_marks_is_noop(self, rename_harness):
        s1 = _mk_section(0, "没有引用标记的正文")
        draft, db, _ = rename_harness([s1], [])

        result = paper_service.renumber_citations(db, draft)

        assert result["citations"] == 0
        assert result["changed_sections"] == []
        assert s1.content == "没有引用标记的正文"


class TestRenderReferences:
    def test_numbers_by_pool_order(self):
        assert paper_service.render_references(_pool(2)) == (
            "[1] 第 1 篇文献\n[2] 第 2 篇文献"
        )

    def test_missing_formatted_uses_placeholder(self):
        text = paper_service.render_references([{"document_id": "x", "formatted": ""}])
        assert text == "[1] （格式缺失）"

    def test_empty_pool_renders_empty_string(self):
        assert paper_service.render_references([]) == ""


# --------------------------------------------------------------------------
# 端点层
# --------------------------------------------------------------------------


def _new_draft(client, user, bearer, title: str = "引用池测试"):
    resp = client.post("/api/v1/papers", json={"title": title}, headers=bearer(user))
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestCitationEndpoints:
    def test_add_citation_renders_references(
        self, client, make_user, make_document, bearer
    ):
        user = make_user()
        document = make_document(owner=user)
        draft = _new_draft(client, user, bearer)

        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(document.id)},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["citations"] == 1
        assert len(body["draft"]["citation_pool"]) == 1

        refs = next(s for s in body["draft"]["sections"] if s["section_kind"] == "references")
        assert refs["char_count"] > 0

        detail = client.get(
            f"/api/v1/papers/{draft['id']}/sections", headers=bearer(user)
        ).json()
        ref_section = next(s for s in detail if s["section_kind"] == "references")
        assert ref_section["content"].startswith("[1] ")

    def test_add_citation_is_idempotent(self, client, make_user, make_document, bearer):
        user = make_user()
        document = make_document(owner=user)
        draft = _new_draft(client, user, bearer)

        for _ in range(2):
            client.post(
                f"/api/v1/papers/{draft['id']}/citations",
                json={"document_id": str(document.id)},
                headers=bearer(user),
            )
        pool = client.get(
            f"/api/v1/papers/{draft['id']}", headers=bearer(user)
        ).json()["citation_pool"]
        assert len(pool) == 1

    def test_add_citation_respects_visibility(self, client, make_user, make_document, bearer):
        """别人的私有文献 → 404，不暴露存在性。"""
        alice = make_user(email="alice@imut.edu.cn")
        bob = make_user(email="bob@imut.edu.cn")
        private_doc = make_document(owner=alice, visibility="private")
        draft = _new_draft(client, bob, bearer)

        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(private_doc.id)},
            headers=bearer(bob),
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "DOCUMENT_NOT_FOUND"

    def test_remove_citation_warns_about_stale_marks(
        self, client, make_user, make_document, bearer
    ):
        user = make_user()
        document = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(document.id)},
            headers=bearer(user),
        )
        # 在引言里写一个 [1]
        sections = client.get(
            f"/api/v1/papers/{draft['id']}/sections", headers=bearer(user)
        ).json()
        intro = next(s for s in sections if s["section_kind"] == "introduction")
        client.put(
            f"/api/v1/papers/sections/{intro['id']}",
            json={"content": "这里有引用 [1]"},
            headers=bearer(user),
        )

        resp = client.delete(
            f"/api/v1/papers/{draft['id']}/citations/{document.id}", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["warnings"]  # 必须提示正文里还有残留标记

    def test_renumber_endpoint(self, client, make_user, make_document, bearer):
        user = make_user()
        d1 = make_document(owner=user, title="文献一")
        d2 = make_document(owner=user, title="文献二")
        draft = _new_draft(client, user, bearer)
        for doc in (d1, d2):
            client.post(
                f"/api/v1/papers/{draft['id']}/citations",
                json={"document_id": str(doc.id)},
                headers=bearer(user),
            )
        # 正文按 [2] 在前、[1] 在后引用
        sections = client.get(
            f"/api/v1/papers/{draft['id']}/sections", headers=bearer(user)
        ).json()
        intro = next(s for s in sections if s["section_kind"] == "introduction")
        client.put(
            f"/api/v1/papers/sections/{intro['id']}",
            json={"content": "[2] 然后 [1]"},
            headers=bearer(user),
        )

        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations/renumber", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["citations"] == 2
        assert body["changed_sections"]

    def test_save_references_section_is_rejected(
        self, client, make_user, bearer
    ):
        user = make_user()
        draft = _new_draft(client, user, bearer)
        refs = next(s for s in draft["sections"] if s["section_kind"] == "references")

        resp = client.put(
            f"/api/v1/papers/sections/{refs['id']}",
            json={"content": "我自己手写的参考文献"},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "SECTION_READONLY"

    @pytest.mark.parametrize(
        ("method", "path", "payload"),
        [
            ("post", "/citations", {"document_id": str(uuid.uuid4())}),
            ("post", "/citations/renumber", None),
            ("delete", f"/citations/{uuid.uuid4()}", None),
        ],
    )
    def test_citation_endpoints_require_auth(self, client, method, path, payload):
        draft_id = uuid.uuid4()
        caller = getattr(client, method)
        kwargs = {"json": payload} if payload is not None else {}
        resp = caller(f"/api/v1/papers/{draft_id}{path}", **kwargs)
        assert resp.status_code == 401
