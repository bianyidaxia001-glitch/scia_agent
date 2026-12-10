"""章节重排（B2）与「已定稿」标记（B3）的接口契约。

这两条都在 paper_sections 上改数据，但**都不该动正文**：
- 重排只改 order_index
- 标记完成只改 is_complete

所以每个 happy path 都配一条「正文没变」的断言。少了它，
「重排顺手把 content 覆盖了」「标记完成把 revision 加一了」
这两种错误在接口返回 200 的情况下完全看不出来。
"""

from __future__ import annotations

import uuid

import pytest


def _new_draft(client, user, bearer, title: str = "重排测试"):
    resp = client.post("/api/v1/papers", json={"title": title}, headers=bearer(user))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _sections(client, user, bearer, draft_id: str) -> list[dict]:
    resp = client.get(f"/api/v1/papers/{draft_id}/sections", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _kinds(sections: list[dict]) -> list[str]:
    return [s["section_kind"] for s in sections]


def _reorder(client, user, bearer, draft_id: str, ids: list[str]):
    return client.post(
        f"/api/v1/papers/{draft_id}/sections/order",
        json={"section_ids": ids},
        headers=bearer(user),
    )


class TestReorderSections:
    def test_reorder_moves_section_and_keeps_content(
        self, client, make_user, bearer
    ):
        """把第 3 章拖到第 1 位：顺序变了，正文与 revision 一字未动。"""
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        assert len(before) >= 3, "新建稿应至少有 3 章，否则这条测不到'换位'"

        # 先给每章写点不同内容，用于证明重排没碰正文。
        # **跳过参考文献**：它由引用池生成，PUT 会被 400 拒掉（这是对的）。
        for index, section in enumerate(before):
            if section["section_kind"] == "references":
                continue
            resp = client.put(
                f"/api/v1/papers/sections/{section['id']}",
                json={"content": f"<p>第 {index} 章正文</p>"},
                headers=bearer(user),
            )
            assert resp.status_code == 200, resp.text

        before = _sections(client, user, bearer, draft["id"])
        third = before[2]
        new_order = [third["id"]] + [s["id"] for s in before if s["id"] != third["id"]]

        resp = _reorder(client, user, bearer, draft["id"], new_order)
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # 返回的就是新顺序
        assert [s["id"] for s in body] == new_order
        assert [s["order_index"] for s in body] == list(range(len(new_order)))
        # 重新查一遍：持久化了，不是只改了返回值
        after = _sections(client, user, bearer, draft["id"])
        assert [s["id"] for s in after] == new_order

        # 正文与 revision 没被顺手改掉
        by_id = {s["id"]: s for s in before}
        for section in after:
            assert section["content"] == by_id[section["id"]]["content"]
            assert section["revision"] == by_id[section["id"]]["revision"]

    def test_swap_adjacent_does_not_hit_unique_constraint(
        self, client, make_user, bearer
    ):
        """相邻两章互换是唯一约束最容易炸的场景（A→B 时 B 还占着目标值）。"""
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        assert len(before) >= 2

        id0, id1 = before[0]["id"], before[1]["id"]
        swapped = [id1, id0] + [s["id"] for s in before[2:]]

        resp = _reorder(client, user, bearer, draft["id"], swapped)
        assert resp.status_code == 200, resp.text
        assert [s["id"] for s in _sections(client, user, bearer, draft["id"])] == swapped

    def test_references_must_stay_last(self, client, make_user, bearer):
        """参考文献拖到中间 → 422，且顺序原样不动。"""
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        refs = [s for s in before if s["section_kind"] == "references"]
        assert refs, "新建稿应自带参考文献章"

        moved = [refs[0]["id"]] + [s["id"] for s in before if s["section_kind"] != "references"]
        resp = _reorder(client, user, bearer, draft["id"], moved)
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "REFERENCES_MUST_BE_LAST"

        # 失败不该留下半截改动
        assert [s["id"] for s in _sections(client, user, bearer, draft["id"])] == [
            s["id"] for s in before
        ]

    def test_duplicate_ids_rejected(self, client, make_user, bearer):
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        ids = [before[0]["id"], before[0]["id"]] + [s["id"] for s in before[1:]]
        resp = _reorder(client, user, bearer, draft["id"], ids)
        assert resp.status_code == 422
        assert resp.json()["code"] == "SECTION_ORDER_DUPLICATE"

    def test_missing_id_rejected(self, client, make_user, bearer):
        """只传一部分 → 422。少传的那章不能当成「保持原位」。"""
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        resp = _reorder(
            client, user, bearer, draft["id"], [s["id"] for s in before[:-1]]
        )
        assert resp.status_code == 422
        body = resp.json()
        assert body["code"] == "SECTION_ORDER_MISMATCH"
        # 报错里要指出少了哪一章，否则用户只能刷新碰运气
        assert before[-1]["id"] in body["detail"]["missing"]

    def test_unknown_id_rejected(self, client, make_user, bearer):
        user = make_user()
        draft = _new_draft(client, user, bearer)
        before = _sections(client, user, bearer, draft["id"])
        ids = [s["id"] for s in before[:-1]] + [str(uuid.uuid4())]
        resp = _reorder(client, user, bearer, draft["id"], ids)
        assert resp.status_code == 422
        assert resp.json()["code"] == "SECTION_ORDER_MISMATCH"

    def test_cannot_reorder_others_draft(self, client, make_user, bearer):
        """别人的稿：进去就 404，连「有哪些章节」都不该泄露。"""
        owner = make_user(email="b2-owner@imut.edu.cn", username="b2owner")
        other = make_user(email="b2-other@imut.edu.cn", username="b2other")
        draft = _new_draft(client, owner, bearer)
        ids = [s["id"] for s in _sections(client, owner, bearer, draft["id"])]

        resp = _reorder(client, other, bearer, draft["id"], ids)
        assert resp.status_code == 404


class TestSectionComplete:
    def test_mark_complete_does_not_touch_revision_or_updated_at(
        self, client, make_user, bearer
    ):
        """标记完成是「状态」不是「正文改动」：revision 与 updated_at 都不该变。

        updated_at 尤其容易写错 —— ORM 的 `onupdate` 在任何 UPDATE 上都会触发，
        每点一次「标记完成」就把「最后修改」刷成现在，那一列就废了。
        """
        user = make_user()
        draft = _new_draft(client, user, bearer)
        section = _sections(client, user, bearer, draft["id"])[0]

        resp = client.patch(
            f"/api/v1/papers/sections/{section['id']}/complete",
            json={"is_complete": True},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["is_complete"] is True
        assert body["revision"] == section["revision"]
        assert body["updated_at"] == section["updated_at"]
        assert body["content"] == section["content"]

        # 取消也一样
        resp = client.patch(
            f"/api/v1/papers/sections/{section['id']}/complete",
            json={"is_complete": False},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        assert resp.json()["is_complete"] is False

    def test_is_complete_listed_in_sections(self, client, make_user, bearer):
        """列表接口必须带出 is_complete —— 大纲视图只调这一个接口。"""
        user = make_user()
        draft = _new_draft(client, user, bearer)
        section = _sections(client, user, bearer, draft["id"])[0]
        client.patch(
            f"/api/v1/papers/sections/{section['id']}/complete",
            json={"is_complete": True},
            headers=bearer(user),
        )
        listed = {s["id"]: s for s in _sections(client, user, bearer, draft["id"])}
        assert listed[section["id"]]["is_complete"] is True
        assert all("is_complete" in s for s in listed.values())

    def test_references_cannot_be_marked(self, client, make_user, bearer):
        user = make_user()
        draft = _new_draft(client, user, bearer)
        refs = next(
            s for s in _sections(client, user, bearer, draft["id"])
            if s["section_kind"] == "references"
        )
        resp = client.patch(
            f"/api/v1/papers/sections/{refs['id']}/complete",
            json={"is_complete": True},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "SECTION_READONLY"

    def test_cannot_mark_others_section(self, client, make_user, bearer):
        owner = make_user(email="b3-owner@imut.edu.cn", username="b3owner")
        other = make_user(email="b3-other@imut.edu.cn", username="b3other")
        draft = _new_draft(client, owner, bearer)
        section = _sections(client, owner, bearer, draft["id"])[0]

        resp = client.patch(
            f"/api/v1/papers/sections/{section['id']}/complete",
            json={"is_complete": True},
            headers=bearer(other),
        )
        assert resp.status_code == 404


class TestReorderPersistenceInvariants:
    def test_reorder_does_not_change_generatable_order_helper(self):
        """重排后 `GENERATABLE_ORDER` 仍是常量集合 —— 防止有人把顺序改成动态的。

        这条不是接口测试，是一句约束断言：生成顺序由章节类型决定，
        与用户拖出来的显示顺序无关。两者混在一起会让「批量生成」按
        拖拽顺序生成，而生成器本身假设了依赖关系（方法在前、结论在后）。
        """
        from app.services.paper import GENERATABLE_ORDER

        kinds = [k.value if hasattr(k, "value") else k for k in GENERATABLE_ORDER]
        # 元组而不是列表：这个顺序不该被调用方改（改了就影响别人的生成顺序）
        assert isinstance(GENERATABLE_ORDER, tuple)
        assert len(kinds) == len(set(kinds)), "生成顺序里有重复章节"
        assert "references" not in kinds, "参考文献由引用池生成，不该出现在生成顺序里"
