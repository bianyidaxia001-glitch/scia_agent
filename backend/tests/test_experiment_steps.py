"""实验执行步骤（B5-19）：方案转步骤、完成时间、越权隔离。

## 这一层要守的是什么

「步骤清单」是唯一把**文献里的方案**变成**我实际做的事**的桥，
它的错误方式都不是崩溃型：

1. **完成时间记错** —— 按位置匹配时，删掉中间一步会让后一步继承前一步的完成时间。
   界面上完全看不出来，只有一个时间错了，而这正是回顾「我那天到底做没做」的依据。
2. **编造参数** —— 方案没给取值却写出「激光功率 200 W」，用户会照着做。
3. **前端时钟写进历史** —— 改系统时间或时区错配，完成时间就不可信了。
4. **换方案不覆盖** —— 两套参数并排堆着，做实验时按错。

测试分三层：纯函数（`build_steps_from_plan` / `normalize_steps`）、
接口（权限与落库）、以及「读出来的老记录是空列表而不是 null」这条兼容性。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.domain import ExperimentPlan
from app.models.experiment import ExperimentRecord
from app.models.user import UserRole
from app.services.experiment_steps import (
    MAX_STEPS,
    build_steps_from_plan,
    normalize_steps,
)


def _plan(**patch) -> ExperimentPlan:
    """带一个参数组合的方案（形状与 `recommend_parameters` 产出一致）。"""
    body = dict(
        owner_id=uuid.uuid4(),
        material="AlSi10Mg",
        target_property="抗拉强度",
        target_value=620.0,
        target_direction="higher_better",
        combinations=[
            {
                "label": "依据最优性能值 抗拉强度 620MPa",
                "source_property_value": "抗拉强度 620MPa",
                "parameters": [
                    {
                        "name": "扫描速度",
                        "unit": "mm/s",
                        "most_common": "1300",
                        "recommended": "800—1300",
                        "support_count": 1,
                        "sample_count": 2,
                    },
                    {
                        "name": "气氛",
                        "unit": "",
                        "most_common": "氦气",
                        "support_count": 1,
                        "sample_count": 1,
                    },
                ],
                "support_chunks": 8,
            }
        ],
        evidence=[],
        support_count=8,
        confidence=0.96,
        caveats="本推荐基于文献证据统计，不是物理仿真结果",
        status="draft",
    )
    body.update(patch)
    return ExperimentPlan(**body)


# ---------------- 纯函数：方案 → 步骤 ----------------


def test_build_steps_from_plan_makes_five_steps() -> None:
    """从方案一键生成 5 步（计划表的验收口径）。"""
    steps = build_steps_from_plan(_plan())
    assert len(steps) == 5


def test_build_steps_contains_parameters_and_target() -> None:
    """参数取值与目标性能要进正文 —— 这是「照着做」的唯一依据。"""
    steps = build_steps_from_plan(_plan())
    texts = [s["text"] for s in steps]

    param_step = next(t for t in texts if "装调" in t)
    assert "扫描速度 800—1300 mm/s" in param_step
    assert "气氛 氦气" in param_step  # 无单位时不留尾空格
    assert "2 项参数" in param_step

    assert any("抗拉强度 ≥ 620" in t for t in texts)


def test_build_steps_flags_missing_parameters_instead_of_inventing() -> None:
    """方案没有参数聚合结果时，如实写「需人工补齐」，不编数字。"""
    steps = build_steps_from_plan(_plan(combinations=[]))
    param_step = steps[1]
    assert "方案未给出" in param_step["text"]
    assert "需人工补齐" in param_step["text"]
    # 整个清单里不该出现任何「参数 = 数字」的形状
    assert all("=" not in s["text"] for s in steps)


def test_build_steps_lower_better_uses_le_sign() -> None:
    """越低越好的指标用 ≤，不是 ≥（方向反了会让人把废品当合格）。"""
    steps = build_steps_from_plan(
        _plan(target_property="孔隙率", target_value=0.5, target_direction="lower_better")
    )
    assert any("孔隙率 ≤ 0.5" in s["text"] for s in steps)


def test_build_steps_without_target_value_omits_comparison_sign() -> None:
    steps = build_steps_from_plan(_plan(target_value=None))
    text = next(s["text"] for s in steps if "测量" in s["text"])
    # 中文之间不加空格
    assert text == "测量抗拉强度，回填到本记录的指标"
    assert "≥" not in text


def test_build_steps_every_step_has_stable_id() -> None:
    """5 条步骤的 id 互不相同且非空 —— 前端 v-for 的 key 与勾选匹配都靠它。"""
    steps = build_steps_from_plan(_plan())
    ids = [s["id"] for s in steps]
    assert len(set(ids)) == 5
    assert all(ids)


def test_build_steps_starts_undone() -> None:
    assert all(s["done"] is False and s["done_at"] is None for s in build_steps_from_plan(_plan()))


# ---------------- 纯函数：勾选与完成时间 ----------------


def test_normalize_sets_done_at_on_first_check() -> None:
    """`done_at` 存成 ISO 字符串 —— JSON 列塞 datetime 会在 commit 时抛 TypeError。"""
    before = normalize_steps([{"id": "a", "text": "备料"}], [])
    done = normalize_steps([{"id": "a", "text": "备料", "done": True}], before)

    assert done[0]["done"] is True
    assert isinstance(done[0]["done_at"], str)
    # 能被解析回带时区的时间，且就是刚才
    stamp = datetime.fromisoformat(done[0]["done_at"])
    assert stamp.tzinfo is not None
    assert abs(datetime.now(timezone.utc) - stamp) < timedelta(minutes=5)


def test_normalize_keeps_existing_done_at_when_still_done() -> None:
    """已完成 → 仍完成：保留原时间。用户点开看一眼再关掉不该改历史。"""
    before = normalize_steps([{"id": "a", "text": "备料", "done": True}], [])
    stamp = before[0]["done_at"]
    again = normalize_steps([{"id": "a", "text": "备料", "done": True}], before)

    assert again[0]["done_at"] == stamp


def test_normalize_clears_done_at_when_unchecked() -> None:
    before = normalize_steps([{"id": "a", "text": "备料", "done": True}], [])
    undone = normalize_steps([{"id": "a", "text": "备料", "done": False}], before)

    assert undone[0]["done"] is False
    assert undone[0]["done_at"] is None


def test_normalize_ignores_client_supplied_done_at() -> None:
    """前端传了假时间也要被覆盖 —— 完成时间只能由服务端写。"""
    fake = "2000-01-01T00:00:00+00:00"
    steps = normalize_steps(
        [{"id": "a", "text": "备料", "done": True, "done_at": fake}],
        [],
    )
    assert steps[0]["done_at"] != fake
    assert datetime.fromisoformat(steps[0]["done_at"]) > datetime(
        2020, 1, 1, tzinfo=timezone.utc
    )


def test_normalize_matches_by_id_not_by_position() -> None:
    """删掉中间一步后，后面步骤的完成时间不能跟着位置走。

    旧实现按 index 匹配：删掉第 1 步后，原第 2 步（已完成于 T1）
    落到下标 0，会继承 T1 的时间；而原第 3 步（已完成于 T2）落到下标 1，
    拿到 T1 —— 两个时间都错，界面上却只是两条不同的日期。
    """
    first = normalize_steps(
        [
            {"id": "a", "text": "备料", "done": True},
            {"id": "b", "text": "装调", "done": True},
        ],
        [],
    )
    # 让两条的完成时间不同，才能区分
    first[0]["done_at"] = "2026-01-01T00:00:00+00:00"
    first[1]["done_at"] = "2026-02-02T00:00:00+00:00"

    after_delete = normalize_steps([{"id": "b", "text": "装调", "done": True}], first)
    assert after_delete[0]["done_at"] == "2026-02-02T00:00:00+00:00"


def test_normalize_drops_empty_text_and_caps_length() -> None:
    steps = normalize_steps(
        [
            {"id": "a", "text": "   "},
            {"id": "b", "text": " 有内容 "},
            {"id": "c", "text": "长" * 400},
        ],
        [],
    )
    assert len(steps) == 2
    assert steps[0]["text"] == "有内容"
    assert len(steps[1]["text"]) == 300


def test_normalize_caps_step_count() -> None:
    many = [{"text": f"步骤 {i}"} for i in range(MAX_STEPS + 10)]
    assert len(normalize_steps(many, [])) == MAX_STEPS


def test_normalize_fills_missing_id() -> None:
    steps = normalize_steps([{"text": "手动加的一步"}], [])
    assert steps[0]["id"]
    assert len(steps[0]["id"]) <= 32


def test_normalize_dedupes_colliding_ids() -> None:
    """同一份 payload 撞 id 时换一个，否则前端 v-for key 重复、勾选串行。"""
    steps = normalize_steps(
        [{"id": "same", "text": "甲"}, {"id": "same", "text": "乙"}],
        [],
    )
    assert steps[0]["id"] != steps[1]["id"]


# ---------------- 接口：权限与落库 ----------------


def _make_record(client, headers, title: str = "LPBF 试制") -> str:
    r = client.post(
        "/api/v1/experiment-records",
        json={"title": title, "conditions": {}, "metrics": []},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _make_plan(db, owner_id) -> ExperimentPlan:
    plan = _plan(owner_id=owner_id)
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def test_new_record_has_empty_steps_not_null(client, make_user, bearer) -> None:
    user = make_user(email="step-new@imut.edu.cn")
    r = client.post(
        "/api/v1/experiment-records",
        json={"title": "新记录"},
        headers=bearer(user),
    )
    assert r.status_code == 200
    assert r.json()["steps"] == []


def test_from_plan_endpoint_writes_five_steps(client, db, make_user, bearer) -> None:
    user = make_user(email="step-from-plan@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)
    plan = _make_plan(db, user.id)

    r = client.post(
        f"/api/v1/experiment-records/{record_id}/steps:from-plan",
        json={"plan_id": str(plan.id)},
        headers=headers,
    )

    assert r.status_code == 200, r.text
    steps = r.json()["steps"]
    assert len(steps) == 5
    assert all(s["done"] is False for s in steps)
    assert any("扫描速度" in s["text"] for s in steps)


def test_from_plan_replaces_existing_steps(client, db, make_user, bearer) -> None:
    """重选方案要整份替换 —— 两套参数并排堆着，做实验容易按错。"""
    user = make_user(email="step-replace@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)
    plan = _make_plan(db, user.id)

    client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "旧的一步", "done": True}]},
        headers=headers,
    )
    r = client.post(
        f"/api/v1/experiment-records/{record_id}/steps:from-plan",
        json={"plan_id": str(plan.id)},
        headers=headers,
    )

    texts = [s["text"] for s in r.json()["steps"]]
    assert "旧的一步" not in texts
    assert len(texts) == 5


def test_from_plan_rejects_other_users_plan(client, db, make_user, bearer) -> None:
    """别人的方案不能拿来转（越权按 404，不泄露存在性）。"""
    me = make_user(email="step-plan-me@imut.edu.cn")
    other = make_user(email="step-plan-other@imut.edu.cn")
    headers = bearer(me)
    record_id = _make_record(client, headers)
    other_plan = _make_plan(db, other.id)

    r = client.post(
        f"/api/v1/experiment-records/{record_id}/steps:from-plan",
        json={"plan_id": str(other_plan.id)},
        headers=headers,
    )
    assert r.status_code == 404


def test_from_plan_rejects_other_users_record(client, db, make_user, bearer) -> None:
    """别人的记录不能写步骤。"""
    owner = make_user(email="step-rec-owner@imut.edu.cn")
    intruder = make_user(email="step-rec-intruder@imut.edu.cn")
    record_id = _make_record(client, bearer(owner))
    plan = _make_plan(db, intruder.id)

    r = client.post(
        f"/api/v1/experiment-records/{record_id}/steps:from-plan",
        json={"plan_id": str(plan.id)},
        headers=bearer(intruder),
    )
    assert r.status_code == 404


def test_patch_steps_returns_done_at_and_keeps_other_fields(
    client, db, make_user, bearer
) -> None:
    """勾选只改 steps：标题、指标、条件一个都不能被顺手清掉。"""
    user = make_user(email="step-patch@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)

    client.patch(
        f"/api/v1/experiment-records/{record_id}",
        json={"metrics": [{"name": "致密度", "value": 99.2, "unit": "%"}]},
        headers=headers,
    )
    r = client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "备料", "done": True}, {"text": "装调"}]},
        headers=headers,
    )

    body = r.json()
    assert body["title"] == "LPBF 试制"
    assert body["metrics"][0]["name"] == "致密度"
    assert [s["done"] for s in body["steps"]] == [True, False]
    assert body["steps"][0]["done_at"] is not None
    assert body["steps"][1]["done_at"] is None


def test_patch_steps_on_other_users_record_is_404(client, make_user, bearer) -> None:
    owner = make_user(email="step-patch-owner@imut.edu.cn")
    intruder = make_user(email="step-patch-intruder@imut.edu.cn")
    record_id = _make_record(client, bearer(owner))

    r = client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "偷改"}]},
        headers=bearer(intruder),
    )
    assert r.status_code == 404


def test_admin_cannot_check_other_users_steps(client, make_user, bearer) -> None:
    """admin 能读别人的实验（列表口径），但不能声明「这一步做完了」。"""
    owner = make_user(email="step-admin-owner@imut.edu.cn")
    admin = make_user(email="step-admin@imut.edu.cn", role=UserRole.admin)
    record_id = _make_record(client, bearer(owner))

    r = client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "替别人勾"}]},
        headers=bearer(admin),
    )
    assert r.status_code == 404


def test_legacy_record_reads_steps_as_empty_list(client, db, make_user, bearer) -> None:
    """迁移前的存量行（steps 为 NULL）读出来必须是 []，否则前端 `steps.length` 崩。"""
    user = make_user(email="step-legacy@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)

    # 模拟迁移前的行：直接写 NULL
    db.execute(
        ExperimentRecord.__table__.update()
        .where(ExperimentRecord.id == uuid.UUID(record_id))
        .values(steps=None)
    )
    db.commit()

    r = client.get(f"/api/v1/experiment-records/{record_id}", headers=headers)
    assert r.status_code == 200
    assert r.json()["steps"] == []


def test_steps_survive_list_query(client, make_user, bearer) -> None:
    """列表接口也要带 steps（左栏的「2/5」进度不额外请求一次）。"""
    user = make_user(email="step-list@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)
    client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "备料", "done": True}]},
        headers=headers,
    )

    r = client.get("/api/v1/experiment-records", headers=headers)
    assert r.status_code == 200
    assert r.json()["items"][0]["steps"][0]["text"] == "备料"


def test_steps_reject_too_many(client, make_user, bearer) -> None:
    user = make_user(email="step-many@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)

    r = client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": f"步骤 {i}"} for i in range(51)]},
        headers=headers,
    )
    assert r.status_code == 422


def test_done_at_is_utc(client, make_user, bearer) -> None:
    """完成时间写 UTC，由前端按本地时区渲染。

    写本地时间会让「完成时间」在换时区后整体偏移 —— 而这个字段恰恰是用来
    回顾「我那天到底做了没有」的。
    """
    user = make_user(email="step-tz@imut.edu.cn")
    headers = bearer(user)
    record_id = _make_record(client, headers)

    r = client.patch(
        f"/api/v1/experiment-records/{record_id}/steps",
        json={"steps": [{"text": "备料", "done": True}]},
        headers=headers,
    )
    stamp = datetime.fromisoformat(r.json()["steps"][0]["done_at"])
    now = datetime.now(timezone.utc)
    assert stamp.tzinfo is not None, "完成时间必须带时区，否则前端按本地时区解析会整体偏移"
    assert abs(now - stamp.astimezone(timezone.utc)) < timedelta(minutes=5)
