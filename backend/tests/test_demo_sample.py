"""示例笔记（G08 样板页）测试。

样板页的价值一半在代码结构，一半在这份测试 —— 组员照抄时，
「新建后能不能取回」「别人的数据能不能看到」「PATCH 不传的字段会不会被清空」
这三条是最容易漏的，这里逐个钉住。

覆盖重点：
1. 数据隔离：A 建的 B 拿不到，且返回 404 而非 403（不暴露存在性）。
2. PATCH 语义：只改传了的字段，没传的保持原样。
3. 输入校验：标题为空 / 超长必须 400，不能靠前端拦。
4. 级联删除：删用户时他的笔记一并消失（验证迁移里的 ondelete）。
"""

from __future__ import annotations

import uuid

from app.models.demo_sample import DemoSample
from app.models.user import UserRole


def _payload(title: str = "第一条笔记", content: str = "正文内容") -> dict:
    return {"title": title, "content": content}


class TestCrud:
    def test_create_returns_201_and_echoes_fields(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=bearer(user)
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["title"] == "第一条笔记"
        assert data["content"] == "正文内容"
        assert uuid.UUID(data["id"])
        assert data["created_at"]

    def test_list_is_empty_for_new_user(self, client, make_user, bearer):
        user = make_user()
        resp = client.get("/api/v1/demo-samples", headers=bearer(user))
        assert resp.status_code == 200
        assert resp.json() == []

    def test_created_item_shows_up_in_list(self, client, make_user, bearer):
        user = make_user()
        headers = bearer(user)
        client.post("/api/v1/demo-samples", json=_payload(), headers=headers)
        resp = client.get("/api/v1/demo-samples", headers=headers)
        assert len(resp.json()) == 1
        assert resp.json()[0]["title"] == "第一条笔记"

    def test_list_is_newest_first(self, client, make_user, bearer, db):
        user = make_user()
        headers = bearer(user)
        # 直接构造两条时间不同的记录，避免依赖请求间隔
        from datetime import UTC, datetime, timedelta

        old = DemoSample(
            owner_id=user.id,
            title="旧的",
            content="",
            created_at=datetime.now(UTC) - timedelta(hours=2),
            updated_at=datetime.now(UTC) - timedelta(hours=2),
        )
        new = DemoSample(
            owner_id=user.id,
            title="新的",
            content="",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db.add_all([old, new])
        db.commit()

        titles = [x["title"] for x in client.get("/api/v1/demo-samples", headers=headers).json()]
        assert titles == ["新的", "旧的"]

    def test_get_detail(self, client, make_user, bearer):
        user = make_user()
        headers = bearer(user)
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=headers
        ).json()
        resp = client.get(f"/api/v1/demo-samples/{created['id']}", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["id"] == created["id"]

    def test_delete_returns_204_and_removes(self, client, make_user, bearer):
        user = make_user()
        headers = bearer(user)
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=headers
        ).json()
        assert client.delete(
            f"/api/v1/demo-samples/{created['id']}", headers=headers
        ).status_code == 204
        assert client.get(
            f"/api/v1/demo-samples/{created['id']}", headers=headers
        ).status_code == 404


class TestDataIsolation:
    """数据隔离是这张表最容易出事的地方，单独一组。"""

    def test_other_users_item_is_404_not_403(
        self, client, make_user, bearer
    ):
        alice = make_user(email="alice@imut.edu.cn")
        bob = make_user(email="bob@imut.edu.cn")
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=bearer(alice)
        ).json()

        resp = client.get(
            f"/api/v1/demo-samples/{created['id']}", headers=bearer(bob)
        )
        # 404 而不是 403：403 等于承认这条记录存在
        assert resp.status_code == 404
        assert resp.json()["code"] == "DEMO_SAMPLE_NOT_FOUND"

    def test_other_users_item_cannot_be_updated_or_deleted(
        self, client, make_user, bearer
    ):
        alice = make_user(email="alice@imut.edu.cn")
        bob = make_user(email="bob@imut.edu.cn")
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=bearer(alice)
        ).json()

        assert client.patch(
            f"/api/v1/demo-samples/{created['id']}",
            json={"title": "被改了"},
            headers=bearer(bob),
        ).status_code == 404
        assert client.delete(
            f"/api/v1/demo-samples/{created['id']}", headers=bearer(bob)
        ).status_code == 404

        # 确认 alice 的数据没被动过
        still = client.get(
            f"/api/v1/demo-samples/{created['id']}", headers=bearer(alice)
        ).json()
        assert still["title"] == "第一条笔记"

    def test_list_only_shows_own_items(self, client, make_user, bearer):
        alice = make_user(email="alice@imut.edu.cn")
        bob = make_user(email="bob@imut.edu.cn")
        client.post("/api/v1/demo-samples", json=_payload("Alice 的"), headers=bearer(alice))
        client.post("/api/v1/demo-samples", json=_payload("Bob 的"), headers=bearer(bob))

        alice_titles = [
            x["title"] for x in client.get("/api/v1/demo-samples", headers=bearer(alice)).json()
        ]
        assert alice_titles == ["Alice 的"]


class TestUpdateSemantics:
    def test_patch_only_updates_given_field(self, client, make_user, bearer):
        """只传 title 时 content 必须保持原样 —— 这是新手最常写错的地方。"""
        user = make_user()
        headers = bearer(user)
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=headers
        ).json()

        resp = client.patch(
            f"/api/v1/demo-samples/{created['id']}",
            json={"title": "改过的标题"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["title"] == "改过的标题"
        assert resp.json()["content"] == "正文内容"  # 没被清空

    def test_patch_can_clear_content(self, client, make_user, bearer):
        """显式传空串是「清空」，应该生效。"""
        user = make_user()
        headers = bearer(user)
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=headers
        ).json()

        resp = client.patch(
            f"/api/v1/demo-samples/{created['id']}",
            json={"content": ""},
            headers=headers,
        )
        assert resp.json()["content"] == ""

    def test_title_is_stripped(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/demo-samples",
            json={"title": "  前后有空格  ", "content": ""},
            headers=bearer(user),
        )
        assert resp.json()["title"] == "前后有空格"


class TestValidation:
    def test_empty_title_rejected(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/demo-samples",
            json={"title": "", "content": "x"},
            headers=bearer(user),
        )
        assert resp.status_code == 422  # pydantic 校验失败

    def test_overlong_title_rejected(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/demo-samples",
            json={"title": "长" * 201, "content": ""},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_unauthenticated_rejected(self, client):
        assert client.get("/api/v1/demo-samples").status_code == 401


class TestCascade:
    def test_deleting_user_removes_his_samples(self, client, make_user, bearer, db):
        """验证迁移里的 ondelete='CASCADE' 真的生效。

        SQLite 默认不开外键，conftest 里开了，所以这条能测出来。
        """
        user = make_user(email="leaving@imut.edu.cn")
        client.post("/api/v1/demo-samples", json=_payload(), headers=bearer(user))

        assert db.query(DemoSample).count() == 1
        db.delete(user)
        db.commit()
        assert db.query(DemoSample).count() == 0


class TestAdminBoundary:
    def test_admin_cannot_see_others_item_through_this_api(
        self, client, make_user, bearer
    ):
        """样板页刻意不做管理员越权读取 —— 管理端是下一轮的事。

        这条测试是「有意为之」的记录：将来有人想加，会先看到这里为什么没加。
        """
        alice = make_user(email="alice@imut.edu.cn")
        admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
        created = client.post(
            "/api/v1/demo-samples", json=_payload(), headers=bearer(alice)
        ).json()
        resp = client.get(
            f"/api/v1/demo-samples/{created['id']}", headers=bearer(admin)
        )
        assert resp.status_code == 404
