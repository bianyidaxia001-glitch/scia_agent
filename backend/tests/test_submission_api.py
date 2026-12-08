"""投稿台账（菜单 #10 降级实现）测试。

重点覆盖：
1. **状态流转必留历史** —— 这是台账的核心价值（算审稿周期）；
2. **样本不足不算平均值** —— 不拿假数字冒充「平均审稿周期」；
3. **权限隔离** —— 越权返回 404 而非 403；
4. **重复设置同一状态不堆历史**。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.user import UserRole


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TestCreateAndList:
    """录入与列表。"""

    def test_create_draft_default_status(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/submissions",
            json={"paper_title": "激光选区熔化孔隙率控制", "venue": "材料工程"},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["status"] == "draft"
        assert data["status_label"] == "草稿"
        # 草稿状态不该自动补投稿时间
        assert data["submitted_at"] is None
        assert data["review_days"] is None

    def test_create_submitted_fills_submitted_at(self, client, make_user, bearer):
        """直接以「已提交」建记录时，没填投稿时间要用现在兜底，否则算不出周期。"""
        user = make_user()
        resp = client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "论文A",
                "venue": "期刊B",
                "status": "submitted",
            },
            headers=bearer(user),
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["submitted_at"] is not None
        assert data["review_days"] is not None
        # 建记录时状态非 draft，应写一条历史
        assert len(data["status_history"]) == 1
        assert data["status_history"][0]["to"] == "submitted"

    def test_list_only_own(self, client, make_user, bearer):
        alice = make_user(email="sa@imut.edu.cn")
        bob = make_user(email="sb@imut.edu.cn")
        client.post(
            "/api/v1/submissions",
            json={"paper_title": "Alice 投稿", "venue": "V1"},
            headers=bearer(alice),
        )
        client.post(
            "/api/v1/submissions",
            json={"paper_title": "Bob 投稿", "venue": "V2"},
            headers=bearer(bob),
        )
        resp = client.get("/api/v1/submissions", headers=bearer(alice))
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["paper_title"] == "Alice 投稿"

    def test_keyword_searches_title_and_venue(self, client, make_user, bearer):
        user = make_user()
        client.post(
            "/api/v1/submissions",
            json={"paper_title": "孔隙率研究", "venue": "材料工程"},
            headers=bearer(user),
        )
        # 按标题搜
        r1 = client.get("/api/v1/submissions?q=孔隙率", headers=bearer(user))
        assert r1.json()["total"] == 1
        # 按期刊名搜
        r2 = client.get("/api/v1/submissions?q=材料工程", headers=bearer(user))
        assert r2.json()["total"] == 1
        # 搜不到
        r3 = client.get("/api/v1/submissions?q=不存在的词", headers=bearer(user))
        assert r3.json()["total"] == 0

    def test_linked_draft_must_be_accessible(self, client, make_user, bearer):
        alice = make_user(email="da@imut.edu.cn")
        bob = make_user(email="db@imut.edu.cn")
        draft_id = client.post(
            "/api/v1/papers", json={"title": "Alice 的论文"}, headers=bearer(alice)
        ).json()["id"]

        # Bob 想挂 Alice 的草稿
        resp = client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "偷挂的",
                "venue": "V",
                "paper_draft_id": draft_id,
            },
            headers=bearer(bob),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "PAPER_DRAFT_NOT_FOUND"

        # Alice 自己挂可以
        ok = client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "自己的",
                "venue": "V",
                "paper_draft_id": draft_id,
            },
            headers=bearer(alice),
        )
        assert ok.status_code == 201


class TestTransition:
    """状态流转与历史。"""

    def _create(self, client, user, bearer, status="submitted"):
        return client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "流转测试",
                "venue": "某期刊",
                "status": status,
            },
            headers=bearer(user),
        ).json()

    def test_transition_appends_history(self, client, make_user, bearer):
        user = make_user()
        record = self._create(client, user, bearer)
        rid = record["id"]
        before = len(record["status_history"])

        resp = client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "under_review", "note": "进入外审"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "under_review"
        assert len(data["status_history"]) == before + 1
        last = data["status_history"][-1]
        assert last["from"] == "submitted"
        assert last["to"] == "under_review"
        assert last["note"] == "进入外审"

    def test_same_status_does_not_pile_history(self, client, make_user, bearer):
        """同一状态重复设置不该堆历史，否则历史里全是无意义条目。"""
        user = make_user()
        record = self._create(client, user, bearer)
        rid = record["id"]

        client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "under_review"},
            headers=bearer(user),
        )
        first = client.get(f"/api/v1/submissions/{rid}", headers=bearer(user)).json()
        n1 = len(first["status_history"])

        client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "under_review", "note": "再点一次"},
            headers=bearer(user),
        )
        second = client.get(f"/api/v1/submissions/{rid}", headers=bearer(user)).json()
        assert len(second["status_history"]) == n1

    def test_accepted_sets_decided_at(self, client, make_user, bearer):
        user = make_user()
        record = self._create(client, user, bearer)
        rid = record["id"]

        resp = client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "accepted"},
            headers=bearer(user),
        )
        data = resp.json()
        assert data["decided_at"] is not None
        assert data["status_label"] == "已录用"

    def test_status_raw_kept_for_other(self, client, make_user, bearer):
        """期刊特殊措辞必须能原样保留，不能被枚举吃掉。"""
        user = make_user()
        record = self._create(client, user, bearer)
        rid = record["id"]

        resp = client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={
                "status": "other",
                "status_raw": "Decision in Process",
            },
            headers=bearer(user),
        )
        data = resp.json()
        assert data["status"] == "other"
        assert data["status_raw"] == "Decision in Process"

    def test_patch_cannot_change_status(self, client, make_user, bearer):
        """PATCH 不能绕开历史直接改状态。"""
        user = make_user()
        record = self._create(client, user, bearer)
        rid = record["id"]

        # PATCH 请求体里塞 status，模型里没有这个字段，应被忽略
        resp = client.patch(
            f"/api/v1/submissions/{rid}",
            json={"status": "accepted", "notes": "试试绕过"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "submitted"  # 未被改动
        assert data["notes"] == "试试绕过"  # 其他字段正常生效


class TestStats:
    """统计与平均审稿周期。"""

    def test_empty_stats(self, client, make_user, bearer):
        user = make_user()
        resp = client.get("/api/v1/submissions/stats", headers=bearer(user))
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["avg_review_days"] is None
        # 必须说明为什么没有平均值
        assert "不足" in data["note"] or "样本" in data["note"]

    def test_small_sample_refuses_average(self, client, make_user, bearer):
        """只有 2 条已结束记录时，不算平均值。"""
        user = make_user()
        for i in range(2):
            rid = client.post(
                "/api/v1/submissions",
                json={
                    "paper_title": f"论文{i}",
                    "venue": "V",
                    "status": "submitted",
                    "submitted_at": (
                        datetime.now(timezone.utc) - timedelta(days=30)
                    ).isoformat(),
                },
                headers=bearer(user),
            ).json()["id"]
            client.post(
                f"/api/v1/submissions/{rid}/transition",
                json={"status": "accepted"},
                headers=bearer(user),
            )

        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        assert data["avg_sample_size"] == 2
        assert data["avg_review_days"] is None
        assert "不足" in data["note"]

    def test_enough_sample_computes_average(self, client, make_user, bearer):
        """3 条起算平均值，天数应接近 30。"""
        user = make_user()
        for i in range(3):
            rid = client.post(
                "/api/v1/submissions",
                json={
                    "paper_title": f"论文{i}",
                    "venue": "V",
                    "status": "submitted",
                    "submitted_at": (
                        datetime.now(timezone.utc) - timedelta(days=30)
                    ).isoformat(),
                },
                headers=bearer(user),
            ).json()["id"]
            client.post(
                f"/api/v1/submissions/{rid}/transition",
                json={"status": "rejected"},
                headers=bearer(user),
            )

        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        assert data["avg_sample_size"] == 3
        assert data["avg_review_days"] is not None
        assert 29 <= data["avg_review_days"] <= 31

    def test_stats_note_mentions_manual(self, client, make_user, bearer):
        """口径说明必须写明「手动更新，不做自动抓取」—— 演示时靠这句话解释降级。"""
        user = make_user()
        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        assert "手动更新" in data["note"]
        assert "自动抓取" in data["note"]

    def test_by_status_grouping(self, client, make_user, bearer):
        user = make_user()
        for st in ("submitted", "submitted", "accepted"):
            client.post(
                "/api/v1/submissions",
                json={"paper_title": "t", "venue": "V", "status": st},
                headers=bearer(user),
            )
        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        counts = {b["status"]: b["count"] for b in data["by_status"]}
        assert counts.get("submitted") == 2
        assert counts.get("accepted") == 1

    def test_overdue_detection(self, client, make_user, bearer):
        """过了跟进时间且仍在审 → 算逾期。"""
        user = make_user()
        past = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "逾期论文",
                "venue": "V",
                "status": "under_review",
                "next_follow_up_at": past,
            },
            headers=bearer(user),
        )
        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        assert data["overdue"] == 1

    def test_closed_record_not_overdue(self, client, make_user, bearer):
        """已结束的记录即使跟进时间过了也不算逾期。"""
        user = make_user()
        past = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        rid = client.post(
            "/api/v1/submissions",
            json={
                "paper_title": "已录用",
                "venue": "V",
                "status": "submitted",
                "next_follow_up_at": past,
            },
            headers=bearer(user),
        ).json()["id"]
        client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "accepted"},
            headers=bearer(user),
        )
        data = client.get(
            "/api/v1/submissions/stats", headers=bearer(user)
        ).json()
        assert data["overdue"] == 0


class TestPermission:
    """权限边界。"""

    def test_other_user_404(self, client, make_user, bearer):
        alice = make_user(email="pa@imut.edu.cn")
        bob = make_user(email="pb@imut.edu.cn")
        rid = client.post(
            "/api/v1/submissions",
            json={"paper_title": "私密投稿", "venue": "V"},
            headers=bearer(alice),
        ).json()["id"]

        assert client.get(
            f"/api/v1/submissions/{rid}", headers=bearer(bob)
        ).status_code == 404
        assert client.patch(
            f"/api/v1/submissions/{rid}", json={"notes": "x"}, headers=bearer(bob)
        ).status_code == 404
        assert client.post(
            f"/api/v1/submissions/{rid}/transition",
            json={"status": "accepted"},
            headers=bearer(bob),
        ).status_code == 404
        assert client.delete(
            f"/api/v1/submissions/{rid}", headers=bearer(bob)
        ).status_code == 404

    def test_admin_sees_all(self, client, make_user, bearer):
        member = make_user(email="mm@imut.edu.cn")
        admin = make_user(email="ad@imut.edu.cn", role=UserRole.admin)
        client.post(
            "/api/v1/submissions",
            json={"paper_title": "会员的投稿", "venue": "V"},
            headers=bearer(member),
        )
        data = client.get("/api/v1/submissions", headers=bearer(admin)).json()
        assert data["total"] == 1

    @pytest.mark.parametrize(
        "method,path",
        [
            ("get", "/api/v1/submissions"),
            ("post", "/api/v1/submissions"),
            ("get", "/api/v1/submissions/stats"),
            ("get", f"/api/v1/submissions/{uuid.uuid4()}"),
        ],
    )
    def test_requires_auth(self, client, method, path):
        assert getattr(client, method)(path).status_code == 401


class TestDelete:
    """删除。"""

    def test_delete_record(self, client, make_user, bearer):
        user = make_user()
        rid = client.post(
            "/api/v1/submissions",
            json={"paper_title": "待删", "venue": "V"},
            headers=bearer(user),
        ).json()["id"]

        assert client.delete(
            f"/api/v1/submissions/{rid}", headers=bearer(user)
        ).status_code == 204
        assert client.get(
            f"/api/v1/submissions/{rid}", headers=bearer(user)
        ).status_code == 404

    def test_archive_hides_from_default_list(self, client, make_user, bearer):
        user = make_user()
        rid = client.post(
            "/api/v1/submissions",
            json={"paper_title": "要归档", "venue": "V"},
            headers=bearer(user),
        ).json()["id"]

        client.patch(
            f"/api/v1/submissions/{rid}",
            json={"is_archived": True},
            headers=bearer(user),
        )
        # 默认不含归档
        assert client.get(
            "/api/v1/submissions", headers=bearer(user)
        ).json()["total"] == 0
        # 显式要才给
        assert client.get(
            "/api/v1/submissions?include_archived=true", headers=bearer(user)
        ).json()["total"] == 1



# ---------------------------------------------------------------------------
# 从论文「投这篇」（B5-36）
# ---------------------------------------------------------------------------


def test_create_submission_with_paper_draft_id(client, make_user, bearer):
    """从论文页跳过来建记录时，`paper_draft_id` 要落库。

    ## 为什么这条比 UI 更重要

    前端传了 id 但后端忽略它，界面看起来完全正常（记录建出来了、标题也对），
    只有「这条投稿投的是哪篇稿子」这条关系丢了 —— 而丢了不会有任何提示。
    """
    owner = make_user()

    draft = client.post(
        "/api/v1/papers",
        json={"title": "孔隙缺陷在线监测方法"},
        headers=bearer(owner),
    )
    assert draft.status_code in (200, 201), draft.text
    draft_id = draft.json()["id"]

    resp = client.post(
        "/api/v1/submissions",
        json={
            "paper_title": "孔隙缺陷在线监测方法",
            "venue": "Additive Manufacturing",
            "paper_draft_id": draft_id,
            "status": "submitted",
        },
        headers=bearer(owner),
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["paper_draft_id"] == draft_id
    assert body["paper_title"] == "孔隙缺陷在线监测方法"


def test_create_submission_without_draft_id_is_allowed(client, make_user, bearer):
    """手动登记（不关联草稿）仍然允许 —— 投的可能是别人写的或已有论文。"""
    owner = make_user()

    resp = client.post(
        "/api/v1/submissions",
        json={
            "paper_title": "外部合作论文",
            "venue": "某期刊",
            "status": "submitted",
        },
        headers=bearer(owner),
    )

    assert resp.status_code == 201, resp.text
    assert resp.json()["paper_draft_id"] is None


def test_draft_id_survives_draft_deletion(client, make_user, bearer):
    """草稿被删后，投稿记录仍在、标题仍在（`ondelete=SET NULL`）。

    ## 为什么这条要测

    台账的价值是「历史上投过什么」。草稿删了就丢记录的话，
    用户整理旧稿时会把投稿历史一起毁掉 —— 而那是算审稿周期、
    以及「这篇以前投过哪」的唯一依据。
    """
    owner = make_user()

    draft = client.post(
        "/api/v1/papers",
        json={"title": "会过期的草稿"},
        headers=bearer(owner),
    )
    draft_id = draft.json()["id"]

    created = client.post(
        "/api/v1/submissions",
        json={
            "paper_title": "会过期的草稿",
            "venue": "期刊A",
            "paper_draft_id": draft_id,
            "status": "submitted",
        },
        headers=bearer(owner),
    ).json()

    client.delete(f"/api/v1/papers/{draft_id}", headers=bearer(owner))

    listed = client.get("/api/v1/submissions", headers=bearer(owner))
    assert listed.status_code == 200
    rows = [r for r in listed.json()["items"] if r["id"] == created["id"]]
    assert len(rows) == 1
    # 关联断了，但标题还在
    assert rows[0]["paper_draft_id"] is None
    assert rows[0]["paper_title"] == "会过期的草稿"
