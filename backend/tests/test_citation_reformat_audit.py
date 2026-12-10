"""换引用样式（A2）与引用完整性体检（A4）。

## 这份测试守的三件事

1. **换样式真的改文本**。原实现 `render_references` 只读池里的 `formatted`
   快照（加入时按 GB/T 7714 算好），所以选 IEEE 屏幕上仍是 GB/T 7714 ——
   这就是「功能在但没用」的典型。修法是池里存字段快照（`meta`），
   渲染时按 style 现场格式化。
2. **换样式不动编号**。正文 `[3]` 换格式后还是 `[3]`：编号是位置指针，
   与样式无关。动了就是「换一次格式，全篇引用错位」。
3. **老数据不能让用户误以为换了**。池里没有 `meta` 的条目只能用旧快照，
   必须回报 `legacy` 计数并给出可操作提示。

## A4 的判据是「数字对不对」，不是「有没有这个接口」

演示库实测 7 悬空 / 31 孤儿。测试用构造数据钉同样的判据：
悬空 = 编号超出池范围；孤儿 = 池里有但正文没引。
"""

from __future__ import annotations

import pytest

from app.core.errors import ApiError
from app.services import paper as paper_service


# --------------------------------------------------------------------------
# 算法层：样式渲染
# --------------------------------------------------------------------------


def _pool_with_meta(size: int = 2) -> list[dict]:
    """带字段快照的池（A2 之后加入的项长这样）。"""
    return [
        {
            "document_id": f"doc-{i}",
            "cite_key": f"Key{i}",
            "formatted": f"第 {i} 篇 GB/T 快照",
            "meta": {
                "title": f"Paper Number {i}",
                "authors": [f"Author{i} One", f"Author{i} Two"],
                "year": 2020 + i,
                "venue": f"Journal {i}",
                "doi": f"10.1000/{i}",
                "volume": "12",
                "issue": "3",
                "pages": "45-52",
                "source_type": "doi",
            },
        }
        for i in range(1, size + 1)
    ]


class TestRenderReferencesByStyle:
    def test_gbt7714_uses_field_snapshot(self):
        out = paper_service.render_references(_pool_with_meta(), "gbt7714")
        assert "[1]" in out and "[2]" in out
        assert "Paper Number 1" in out
        # 不应出现旧的 formatted 快照 —— 说明真的重新格式化了
        assert "第 1 篇 GB/T 快照" not in out

    def test_ieee_differs_from_gbt7714(self):
        gbt = paper_service.render_references(_pool_with_meta(), "gbt7714")
        ieee = paper_service.render_references(_pool_with_meta(), "ieee")
        assert gbt != ieee
        # IEEE 的题名带引号且逗号在引号内
        assert '"Paper Number 1,"' in ieee

    def test_mla_and_chicago_render(self):
        mla = paper_service.render_references(_pool_with_meta(), "mla")
        chi = paper_service.render_references(_pool_with_meta(), "chicago")
        assert "vol. 12" in mla and "no. 3" in mla
        # Chicago 把年份紧跟作者
        assert "2021." in chi
        assert mla != chi

    def test_legacy_pool_without_meta_falls_back(self):
        """老数据：没有 meta，只能用 formatted 快照。

        关键是不能崩、也不能把那一条吞掉 —— 少一条参考文献比格式没换更严重。
        """
        pool = [
            {"document_id": "d1", "cite_key": "K1", "formatted": "老快照一"},
            {"document_id": "d2", "cite_key": "K2", "formatted": "老快照二", "meta": None},
        ]
        out = paper_service.render_references(pool, "ieee")
        assert "老快照一" in out
        assert "老快照二" in out
        assert "[1]" in out and "[2]" in out

    def test_numbering_is_by_pool_position_not_style(self):
        """编号 = 池位置，与样式无关。换样式不该让编号漂移。"""
        pool = _pool_with_meta(3)
        for style in ("gbt7714", "ieee", "apa", "mla", "chicago"):
            out = paper_service.render_references(pool, style)
            lines = [l for l in out.split("\n") if l.startswith("[")]
            assert len(lines) == 3, f"{style} 少了条目：{out}"
            assert lines[0].startswith("[1]")
            assert lines[2].startswith("[3]")

    def test_empty_pool_renders_empty(self):
        assert paper_service.render_references([], "ieee") == ""


# --------------------------------------------------------------------------
# 端点层：样式清单 / 换样式 / 体检
# --------------------------------------------------------------------------


def _new_draft(client, user, bearer, title: str = "A2 测试稿"):
    resp = client.post("/api/v1/papers", json={"title": title}, headers=bearer(user))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _sections(client, user, bearer, draft_id: str) -> list[dict]:
    resp = client.get(f"/api/v1/papers/{draft_id}/sections", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    return resp.json() if isinstance(resp.json(), list) else resp.json().get("items", [])


def _set_section(client, user, bearer, draft_id: str, section: dict, content: str) -> None:
    """保存章节正文。路径是 `/papers/sections/{id}` —— **不带 draft_id**。

    踩过一次：按 `/papers/{draft_id}/sections/{id}` 写会 404，而 404 在这里
    很像「章节不存在」，实际是路径错了。
    """
    resp = client.put(
        f"/api/v1/papers/sections/{section['id']}",
        json={"content": content, "expected_revision": section.get("revision")},
        headers=bearer(user),
    )
    assert resp.status_code in (200, 201), resp.text


class TestStyleCatalog:
    def test_styles_listed_by_backend(self, client, make_user, bearer):
        """样式清单由后端给 —— 前端硬编码会导致「后端支持但界面没有」。"""
        resp = client.get("/api/v1/papers/citation-styles", headers=bearer(make_user()))
        assert resp.status_code == 200, resp.text
        values = [item["value"] for item in resp.json()]
        assert "gbt7714" in values
        assert "ieee" in values
        assert "mla" in values, "A2 新增样式没出现在清单里"
        assert "chicago" in values
        # 每个都要有中文名，否则下拉里是一串英文 key
        for item in resp.json():
            assert item["label"] and item["label"] != item["value"]


class TestReformatEndpoint:
    def test_reformat_changes_references_text(
        self, client, make_user, make_document, bearer
    ):
        user = make_user()
        doc = make_document(owner=user, title="Laser Powder Bed Fusion Study")
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )

        before = next(
            (s for s in _sections(client, user, bearer, draft["id"])
             if s["section_kind"] == "references"),
            None,
        )
        assert before is not None

        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "ieee"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["style"] == "ieee"
        assert body["updated"] == 1
        # 新加的文献有 meta，不该报 legacy
        assert body["legacy"] == 0

        after = next(
            (s for s in _sections(client, user, bearer, draft["id"])
             if s["section_kind"] == "references"),
            None,
        )
        assert after is not None
        assert after["content"] != before["content"], "换样式后参考文献章没变"

    def test_reformat_is_idempotent(self, client, make_user, make_document, bearer):
        """同一样式连点两次，第二次不该再改内容 —— 否则 revision 一直涨，
        前端的乐观锁每次保存都冲突。"""
        user = make_user()
        doc = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )
        first = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "apa"},
            headers=bearer(user),
        )
        assert first.status_code == 200
        second = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "apa"},
            headers=bearer(user),
        )
        assert second.status_code == 200
        assert second.json()["updated"] == 0, "同一样式重复应用不该再改内容"

    def test_reformat_does_not_touch_body_marks(
        self, client, make_user, make_document, bearer
    ):
        """编号是位置指针，换样式不该动正文。"""
        user = make_user()
        doc = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )
        intro = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        _set_section(client, user, bearer, draft["id"], intro, "<p>见 [1] 的结论</p>")

        client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "ieee"},
            headers=bearer(user),
        )
        after = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        assert "[1]" in after["content"]

    def test_unknown_style_rejected(self, client, make_user, make_document, bearer):
        user = make_user()
        doc = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )
        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "no-such-style"},
            headers=bearer(user),
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "UNSUPPORTED_CITATION_STYLE"

    def test_empty_pool_rejected(self, client, make_user, bearer):
        user = make_user()
        draft = _new_draft(client, user, bearer)
        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "ieee"},
            headers=bearer(user),
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "EMPTY_CITATION_POOL"

    def test_reformat_requires_ownership(self, client, make_user, make_document, bearer):
        # `make_user()` 的默认 email/username 是同一套，调两次会撞 UNIQUE 约束
        owner = make_user(email="a2-owner@imut.edu.cn", username="a2owner")
        other = make_user(email="a2-other@imut.edu.cn", username="a2other")
        doc = make_document(owner=owner)
        draft = _new_draft(client, owner, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(owner),
        )
        resp = client.post(
            f"/api/v1/papers/{draft['id']}/citations/reformat",
            json={"style": "ieee"},
            headers=bearer(other),
        )
        assert resp.status_code in (403, 404), resp.text


class TestCitationAudit:
    def test_audit_counts_dangling_and_orphans(
        self, client, make_user, make_document, bearer
    ):
        """构造「2 条文献进池 + 正文引 [1] 和 [9]」：

        - `[9]` 超出池范围（池只有 2 条）→ 1 处悬空
        - 池第 2 条没被引用 → 1 条孤儿
        """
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
        intro = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        _set_section(
            client, user, bearer, draft["id"], intro,
            "<p>孔隙率降低 12%[1]，另有未解引用[9]。</p>",
        )

        resp = client.get(
            f"/api/v1/papers/{draft['id']}/citations/audit", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total_pool"] == 2
        assert body["total_marks"] == 2
        assert [d["index"] for d in body["dangling"]] == [9]
        assert [o["index"] for o in body["orphans"]] == [2]
        # 悬空项要带上下文，否则用户不知道该改哪句话
        assert body["dangling"][0]["context"]
        assert "9" in body["dangling"][0]["context"]
        # 有两条 warning，一条讲悬空、一条讲孤儿
        assert len(body["warnings"]) == 2

    def test_audit_clean_draft_has_no_warnings(
        self, client, make_user, make_document, bearer
    ):
        """对照组：引用齐全时不该报问题。

        没有这一条，上面的测试可以靠「永远报警」通过。
        """
        user = make_user()
        doc = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )
        intro = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        _set_section(client, user, bearer, draft["id"], intro, "<p>见 [1]。</p>")

        body = client.get(
            f"/api/v1/papers/{draft['id']}/citations/audit", headers=bearer(user)
        ).json()
        assert body["dangling"] == []
        assert body["orphans"] == []
        assert body["warnings"] == []

    def test_audit_is_read_only(self, client, make_user, make_document, bearer):
        """体检不该改任何东西 —— 连点两次结果相同、正文不变。"""
        user = make_user()
        doc = make_document(owner=user)
        draft = _new_draft(client, user, bearer)
        client.post(
            f"/api/v1/papers/{draft['id']}/citations",
            json={"document_id": str(doc.id)},
            headers=bearer(user),
        )
        intro = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        _set_section(client, user, bearer, draft["id"], intro, "<p>见 [1] 与 [7]。</p>")
        first = client.get(
            f"/api/v1/papers/{draft['id']}/citations/audit", headers=bearer(user)
        ).json()
        second = client.get(
            f"/api/v1/papers/{draft['id']}/citations/audit", headers=bearer(user)
        ).json()
        assert first == second

        after = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "introduction"
        )
        assert "[7]" in after["content"], "体检不该顺手把悬空标记删掉"
