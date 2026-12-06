"""保存的检索（B3-6）。

## 判据（计划表原话）

「保存后侧栏出现，点击回填检索条件并执行」

## 这里守的四件事

1. **只存最小集**：`page` 之类的 UI 状态不能进来 —— 存了会出现
   「点开分类回到第 3 页」这种怪行为；
2. **重名 409**：自动加「（2）」会让人以为保存成功了两次；
3. **越权 404**：别人的分类连存在性都不该暴露（本站统一口径）；
4. **往返一致**：存进去什么，读出来就是什么（`query_json` 是 JSON 列，
   SQLite 读回来可能是 `str`，这一步能抓到序列化问题）。
"""

from __future__ import annotations

import uuid

import pytest

BASE = "/api/v1/library/saved-searches"

QUERY = {
    "q": "激光",
    "tag": "材料科学",
    "starred": True,
    "year": 2024,
    "project_id": "",
    "sort": "year",
    "order": "desc",
}


def _create(client, headers, name="金融 + 星标", query=None):
    payload = {"name": name, "query": query if query is not None else QUERY}
    return client.post(BASE, headers=headers, json=payload)


class TestCreate:
    def test_create_and_roundtrip(self, client, make_user, bearer):
        """存进去什么，读出来就是什么 —— JSON 列在 SQLite 上读回可能是 str。"""
        user = make_user(email="ss-create@imut.edu.cn")
        headers = bearer(user)

        created = _create(client, headers)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["name"] == "金融 + 星标"
        assert body["query"] == QUERY

        listed = client.get(BASE, headers=headers).json()
        assert len(listed["items"]) == 1
        # 往返后**逐字段相等**，不能只是「有个 dict」
        assert listed["items"][0]["query"] == QUERY

    def test_query_defaults_fill_missing_fields(self, client, make_user, bearer):
        """只传 q 也能存：其余字段用默认值，前端不必每次都传全。"""
        user = make_user(email="ss-default@imut.edu.cn")
        headers = bearer(user)
        resp = _create(client, headers, name="只有关键词", query={"q": "增材"})
        assert resp.status_code == 201, resp.text
        query = resp.json()["query"]
        assert query["q"] == "增材"
        assert query["starred"] is False
        assert query["sort"] == ""

    def test_page_is_rejected(self, client, make_user, bearer):
        """**`page` 必须存不进来**：存了会导致「点开分类回到第 3 页」。"""
        user = make_user(email="ss-page@imut.edu.cn")
        headers = bearer(user)
        resp = _create(client, headers, name="带页码", query={**QUERY, "page": 3})
        assert resp.status_code == 422, resp.text

    def test_duplicate_name_409(self, client, make_user, bearer):
        user = make_user(email="ss-dup@imut.edu.cn")
        headers = bearer(user)
        assert _create(client, headers, name="同名").status_code == 201
        second = _create(client, headers, name="同名")
        assert second.status_code == 409
        assert second.json()["code"] == "SAVED_SEARCH_NAME_TAKEN"

    def test_same_name_across_users_is_fine(self, client, make_user, bearer):
        """唯一约束是 (owner_id, name) —— 两个人各自有「金融」很正常。"""
        alice = make_user(email="ss-alice@imut.edu.cn")
        bob = make_user(email="ss-bob@imut.edu.cn")
        assert _create(client, bearer(alice), name="金融").status_code == 201
        assert _create(client, bearer(bob), name="金融").status_code == 201

    def test_name_is_trimmed(self, client, make_user, bearer):
        user = make_user(email="ss-trim@imut.edu.cn")
        headers = bearer(user)
        body = _create(client, headers, name="  带空格  ").json()
        assert body["name"] == "带空格"

    def test_limit_per_user(self, client, make_user, bearer):
        """上限 20：侧栏放不下更多，再多说明是在当搜索历史用。"""
        user = make_user(email="ss-limit@imut.edu.cn")
        headers = bearer(user)
        for i in range(20):
            assert _create(client, headers, name=f"分类 {i}").status_code == 201
        resp = _create(client, headers, name="第 21 个")
        assert resp.status_code == 422
        assert resp.json()["code"] == "SAVED_SEARCH_LIMIT"


class TestList:
    def test_only_own(self, client, make_user, bearer):
        alice = make_user(email="ss-list-a@imut.edu.cn")
        bob = make_user(email="ss-list-b@imut.edu.cn")
        _create(client, bearer(alice), name="A 的")
        _create(client, bearer(bob), name="B 的")

        listed = client.get(BASE, headers=bearer(alice)).json()
        assert [item["name"] for item in listed["items"]] == ["A 的"]

    def test_ordered_by_created(self, client, make_user, bearer):
        """按创建时间正序：侧栏每次打开顺序一致，不会跳。"""
        user = make_user(email="ss-order@imut.edu.cn")
        headers = bearer(user)
        for name in ("第一个", "第二个", "第三个"):
            _create(client, headers, name=name)
        listed = client.get(BASE, headers=headers).json()
        assert [item["name"] for item in listed["items"]] == ["第一个", "第二个", "第三个"]

    def test_empty(self, client, make_user, bearer):
        user = make_user(email="ss-empty@imut.edu.cn")
        assert client.get(BASE, headers=bearer(user)).json()["items"] == []


class TestUpdate:
    def test_rename_only(self, client, make_user, bearer):
        """只改名时**不该被迫重传整份条件**。"""
        user = make_user(email="ss-rename@imut.edu.cn")
        headers = bearer(user)
        created = _create(client, headers).json()

        resp = client.patch(f"{BASE}/{created['id']}", headers=headers, json={"name": "改过的名字"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "改过的名字"
        assert resp.json()["query"] == QUERY  # 条件没被清掉

    def test_update_query_only(self, client, make_user, bearer):
        user = make_user(email="ss-updq@imut.edu.cn")
        headers = bearer(user)
        created = _create(client, headers).json()

        new_query = {"q": "缺陷", "starred": False}
        resp = client.patch(f"{BASE}/{created['id']}", headers=headers, json={"query": new_query})
        assert resp.status_code == 200, resp.text
        assert resp.json()["query"]["q"] == "缺陷"
        assert resp.json()["name"] == created["name"]

    def test_rename_to_existing_409(self, client, make_user, bearer):
        user = make_user(email="ss-dup2@imut.edu.cn")
        headers = bearer(user)
        _create(client, headers, name="甲")
        second = _create(client, headers, name="乙").json()
        resp = client.patch(f"{BASE}/{second['id']}", headers=headers, json={"name": "甲"})
        assert resp.status_code == 409

    def test_others_404(self, client, make_user, bearer):
        alice = make_user(email="ss-other-a@imut.edu.cn")
        bob = make_user(email="ss-other-b@imut.edu.cn")
        created = _create(client, bearer(alice)).json()
        resp = client.patch(
            f"{BASE}/{created['id']}", headers=bearer(bob), json={"name": "偷改"}
        )
        assert resp.status_code == 404


class TestDelete:
    def test_delete(self, client, make_user, bearer):
        user = make_user(email="ss-del@imut.edu.cn")
        headers = bearer(user)
        created = _create(client, headers).json()
        assert client.delete(f"{BASE}/{created['id']}", headers=headers).status_code == 204
        assert client.get(BASE, headers=headers).json()["items"] == []

    def test_delete_others_404(self, client, make_user, bearer):
        alice = make_user(email="ss-del-a@imut.edu.cn")
        bob = make_user(email="ss-del-b@imut.edu.cn")
        created = _create(client, bearer(alice)).json()
        resp = client.delete(f"{BASE}/{created['id']}", headers=bearer(bob))
        assert resp.status_code == 404
        # A 的那条还在
        assert len(client.get(BASE, headers=bearer(alice)).json()["items"]) == 1

    def test_delete_unknown_404(self, client, make_user, bearer):
        user = make_user(email="ss-del-x@imut.edu.cn")
        resp = client.delete(f"{BASE}/{uuid.uuid4()}", headers=bearer(user))
        assert resp.status_code == 404


class TestAudit:
    def test_create_and_delete_are_audited(self, client, db, make_user, bearer):
        """增删都落审计：用户回头要能查「我这个分类什么时候没了」。"""
        from sqlalchemy import select

        from app.models.audit import AuditLog

        user = make_user(email="ss-audit@imut.edu.cn")
        headers = bearer(user)
        created = _create(client, headers).json()
        client.delete(f"{BASE}/{created['id']}", headers=headers)

        db.expire_all()
        actions = [
            row.action
            for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()
        ]
        assert "saved_search.create" in actions
        assert "saved_search.delete" in actions


@pytest.mark.parametrize("bad_query,reason", [
    ({"sort": "x" * 40}, "超长排序字段名"),
    ({"year": 1200}, "年份越界"),
    ({"q": "x" * 300}, "关键词超长"),
])
def test_invalid_query_rejected(client, make_user, bearer, bad_query, reason):
    """非法条件直接 422 —— 存进去只会在点开时静默失效。"""
    user = make_user(email=f"ss-bad-{abs(hash(reason)) % 9999}@imut.edu.cn")
    resp = _create(client, bearer(user), name="坏条件", query=bad_query)
    assert resp.status_code == 422, f"{reason}: {resp.text}"
