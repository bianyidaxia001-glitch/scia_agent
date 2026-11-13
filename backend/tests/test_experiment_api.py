"""实验记录（菜单 #6 左栏）：鉴权、owner 隔离、指标归一化。

钉住三件容易静默出错的事：
1. 普通用户只能看自己的实验，别人的必须 404（不能泄露存在性）；
2. 管理员可以看全部，但写操作仍只认 owner；
3. 非数值指标不进 metrics_key——否则对比页拿它去和文献数值匹配会永远匹配不上。
"""

from __future__ import annotations

import pytest


def _payload(**patch):
    body = {
        "title": "激光功率 200W 成形试验",
        "status": "finished",
        "conditions": {"激光功率": "200 W", "扫描速度": "800 mm/s"},
        "metrics": [
            {"name": "致密度", "value": 99.2, "unit": "%"},
            {"name": "抗拉强度", "value": "420", "unit": "MPa"},
            {"name": "表面粗糙度", "value": "未测", "unit": None},
        ],
    }
    body.update(patch)
    return body


def test_requires_login(client) -> None:
    r = client.get("/api/v1/experiment-records")
    assert r.status_code == 401


def test_create_returns_metrics_key_with_numeric_only(client, make_user, bearer) -> None:
    """只有能转成数字的指标进 metrics_key；文本值（未测）被跳过。"""
    user = make_user(email="exp1@imut.edu.cn")
    r = client.post(
        "/api/v1/experiment-records",
        json=_payload(),
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "激光功率 200W 成形试验"
    assert len(body["metrics"]) == 3
    assert body["metrics_key"] == {"致密度": 99.2, "抗拉强度": 420.0}


def test_list_only_returns_own_records(client, make_user, bearer) -> None:
    """别人的实验不能出现在列表里。"""
    owner = make_user(email="exp2-owner@imut.edu.cn")
    other = make_user(email="exp2-other@imut.edu.cn")

    client.post("/api/v1/experiment-records", json=_payload(title="我的实验"), headers=bearer(owner))

    r = client.get("/api/v1/experiment-records", headers=bearer(other))
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert r.json()["total"] == 0


def test_admin_sees_all_records(client, make_user, bearer) -> None:
    """管理员能看全部（便于汇总演示）。"""
    from app.models.user import UserRole

    owner = make_user(email="exp3-owner@imut.edu.cn")
    admin = make_user(email="exp3-admin@imut.edu.cn", role=UserRole.admin)

    client.post("/api/v1/experiment-records", json=_payload(), headers=bearer(owner))

    r = client.get("/api/v1/experiment-records", headers=bearer(admin))
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_get_other_users_record_returns_404(client, make_user, bearer) -> None:
    """别人的记录当作不存在，不能泄露存在性。"""
    owner = make_user(email="exp4-owner@imut.edu.cn")
    other = make_user(email="exp4-other@imut.edu.cn")

    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(owner)
    ).json()

    r = client.get(f"/api/v1/experiment-records/{created['id']}", headers=bearer(other))
    assert r.status_code == 404


def test_admin_cannot_edit_others_record(client, make_user, bearer) -> None:
    """admin 只放开读，写操作仍严格按 owner，避免误改他人数据。"""
    from app.models.user import UserRole

    owner = make_user(email="exp5-owner@imut.edu.cn")
    admin = make_user(email="exp5-admin@imut.edu.cn", role=UserRole.admin)

    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(owner)
    ).json()

    r = client.patch(
        f"/api/v1/experiment-records/{created['id']}",
        json={"title": "被 admin 改了"},
        headers=bearer(admin),
    )
    assert r.status_code == 404


def test_admin_can_read_others_record_detail(client, make_user, bearer) -> None:
    """admin 在列表里能看到别人的记录，详情也必须能打开。

    回归用：曾经列表对 admin 放开、详情却只判 owner，
    造成「列表有这条、点进去 404」的错位（演示时点他人记录直接失败）。
    """
    from app.models.user import UserRole

    owner = make_user(email="exp6-owner@imut.edu.cn")
    admin = make_user(email="exp6-admin@imut.edu.cn", role=UserRole.admin)

    created = client.post(
        "/api/v1/experiment-records", json=_payload(title="组员的实验"), headers=bearer(owner)
    ).json()

    r = client.get(f"/api/v1/experiment-records/{created['id']}", headers=bearer(admin))
    assert r.status_code == 200
    assert r.json()["title"] == "组员的实验"


def test_admin_can_compare_others_record(client, make_user, bearer) -> None:
    """对比与详情同口径：admin 能对比别人的记录，不能只开一半。"""
    from app.models.user import UserRole

    owner = make_user(email="exp7-owner@imut.edu.cn")
    admin = make_user(email="exp7-admin@imut.edu.cn", role=UserRole.admin)

    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(owner)
    ).json()

    r = client.post(
        f"/api/v1/experiment-records/{created['id']}/compare",
        json={"document_ids": []},
        headers=bearer(admin),
    )
    assert r.status_code == 200
    assert r.json()["record_id"] == created["id"]


def test_admin_can_request_advice_for_others_record(client, make_user, bearer) -> None:
    """生成分析同口径：admin 对别人的记录也能分析（无对比数据时不调模型）。"""
    from app.models.user import UserRole

    owner = make_user(email="exp8-owner@imut.edu.cn")
    admin = make_user(email="exp8-admin@imut.edu.cn", role=UserRole.admin)

    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(owner)
    ).json()

    r = client.post(
        f"/api/v1/experiment-records/{created['id']}/advice",
        json={"document_ids": []},
        headers=bearer(admin),
    )
    assert r.status_code == 200
    assert r.json()["record_id"] == created["id"]


def test_admin_cannot_delete_others_record(client, make_user, bearer) -> None:
    """删除属于写操作，admin 同样不能删别人的。"""
    from app.models.user import UserRole

    owner = make_user(email="exp9-owner@imut.edu.cn")
    admin = make_user(email="exp9-admin@imut.edu.cn", role=UserRole.admin)

    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(owner)
    ).json()

    r = client.delete(
        f"/api/v1/experiment-records/{created['id']}", headers=bearer(admin)
    )
    assert r.status_code == 404

    # 确认记录还在
    still = client.get(
        f"/api/v1/experiment-records/{created['id']}", headers=bearer(owner)
    )
    assert still.status_code == 200


def test_update_metrics_recomputes_metrics_key(client, make_user, bearer) -> None:
    """改指标但没给 metrics_key 时必须自动重算，否则检索键会留着旧值。"""
    user = make_user(email="exp6@imut.edu.cn")
    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(user)
    ).json()
    assert created["metrics_key"]["致密度"] == 99.2

    r = client.patch(
        f"/api/v1/experiment-records/{created['id']}",
        json={"metrics": [{"name": "致密度", "value": 97.5, "unit": "%"}]},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    assert r.json()["metrics_key"] == {"致密度": 97.5}


def test_delete_removes_record(client, make_user, bearer) -> None:
    user = make_user(email="exp7@imut.edu.cn")
    created = client.post(
        "/api/v1/experiment-records", json=_payload(), headers=bearer(user)
    ).json()

    r = client.delete(f"/api/v1/experiment-records/{created['id']}", headers=bearer(user))
    assert r.status_code == 200

    assert client.get(
        f"/api/v1/experiment-records/{created['id']}", headers=bearer(user)
    ).status_code == 404


def test_invalid_status_filter_rejected(client, make_user, bearer) -> None:
    user = make_user(email="exp8@imut.edu.cn")
    r = client.get(
        "/api/v1/experiment-records",
        params={"status": "whatever"},
        headers=bearer(user),
    )
    assert r.status_code == 422


def test_empty_title_rejected(client, make_user, bearer) -> None:
    """空标题在参数校验阶段拦掉，不进业务层。"""
    user = make_user(email="exp9@imut.edu.cn")
    r = client.post(
        "/api/v1/experiment-records",
        json=_payload(title=""),
        headers=bearer(user),
    )
    assert r.status_code == 422


def test_status_filter_works(client, make_user, bearer) -> None:
    user = make_user(email="exp10@imut.edu.cn")
    client.post(
        "/api/v1/experiment-records", json=_payload(title="已完成", status="finished"), headers=bearer(user)
    )
    client.post(
        "/api/v1/experiment-records", json=_payload(title="计划中", status="planning"), headers=bearer(user)
    )

    r = client.get(
        "/api/v1/experiment-records",
        params={"status": "finished"},
        headers=bearer(user),
    )
    assert r.status_code == 200
    titles = [i["title"] for i in r.json()["items"]]
    assert titles == ["已完成"]
