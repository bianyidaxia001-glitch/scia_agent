"""实验记录修改留痕（B5-22）：只记字段不存快照。

## 这一层要守的是什么

留痕的价值全在**准确与安静**上，错法都不报错：

1. **「没改」也记一条** —— 打开弹窗看一眼再点保存，前端会照实 PATCH 一遍没变的值。
   记下来之后「最近修改」全是「改了 标题」，而实际什么都没动，留痕就废了。
2. **键顺序变化被当成修改** —— `{"功率":200,"速度":800}` 与 `{"速度":800,"功率":200}`
   是同一个值，`dict.__ne__` 却说不同。
3. **`metrics_key` 被算成一项** —— 它是 `metrics` 的派生字段，会让「改一项指标」
   变成「改了指标、指标键」两处。
4. **无上限** —— 反复调参一下午能产生几百条，`PATCH` 的响应体越来越大。
5. **「谁改的」查不到当时的人** —— 用户改名后 join 出来的名字与当时不符。
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services import experiment_revision as revision


class _FakeUser:
    """够 `make_entry` 用的最小用户对象。"""

    def __init__(self, name: str = "组员A") -> None:
        import uuid

        self.id = uuid.uuid4()
        self.full_name = name
        self.username = name
        self.email = "a@imut.edu.cn"


# ---------------- diff_fields ----------------


def test_no_change_gives_empty_list() -> None:
    """没改 → 空列表。这是「打开看一眼再保存」不该留痕的唯一保证。"""
    before = {"title": "实验一", "status": "finished"}
    after = {"title": "实验一", "status": "finished"}
    assert revision.diff_fields(before, after) == []


def test_changed_fields_are_listed_in_display_order() -> None:
    before = {"title": "旧标题", "status": "planning", "notes": None}
    after = {"title": "新标题", "status": "running", "notes": None}
    # 顺序按 FIELD_LABELS（title 在 status 之前），不按字典顺序
    assert revision.diff_fields(before, after) == ["title", "status"]


def test_key_order_is_not_a_change() -> None:
    """键顺序不同但内容相同 → 不算改。

    不规范化的话，前端把 conditions 重排一次就留一条痕，
    而用户只是打开弹窗点了保存。
    """
    before = {"conditions": {"功率": 200, "速度": 800}}
    after = {"conditions": {"速度": 800, "功率": 200}}
    assert revision.diff_fields(before, after) == []


def test_list_order_does_change_count() -> None:
    """列表顺序变了**算改** —— 指标行的顺序是用户拖出来的，是真实变更。"""
    before = {"metrics": [{"name": "A"}, {"name": "B"}]}
    after = {"metrics": [{"name": "B"}, {"name": "A"}]}
    assert revision.diff_fields(before, after) == ["metrics"]


def test_metrics_key_is_never_tracked() -> None:
    """派生字段不单独成项。"""
    before = {"metrics": [], "metrics_key": {}}
    after = {"metrics": [], "metrics_key": {"致密度": 99.2}}
    assert revision.diff_fields(before, after) == []


def test_missing_key_means_not_submitted() -> None:
    """`after` 里没有的键 = 「本次没提交」，不是「改成了 None」。"""
    before = {"title": "实验一", "notes": "旧备注"}
    after = {"title": "实验二"}
    assert revision.diff_fields(before, after) == ["title"]


def test_none_to_value_is_a_change() -> None:
    before = {"notes": None}
    after = {"notes": "补了备注"}
    assert revision.diff_fields(before, after) == ["notes"]


def test_empty_dict_to_empty_dict_is_not_a_change() -> None:
    before = {"conditions": {}}
    after = {"conditions": {}}
    assert revision.diff_fields(before, after) == []


# ---------------- summarize ----------------


def test_summary_uses_chinese_labels() -> None:
    assert revision.summarize(["title", "metrics"]) == "改了 标题、指标"


def test_summary_collapses_more_than_three() -> None:
    """超过 3 项只列前两个 —— 全列会被列表截断，截断后等于没写。"""
    text = revision.summarize(["title", "status", "metrics", "notes"])
    assert text == "改了 标题、状态 等 4 项"


def test_summary_is_empty_for_no_fields() -> None:
    assert revision.summarize([]) == ""


# ---------------- make_entry ----------------


def test_entry_has_who_and_when() -> None:
    user = _FakeUser("组员A")
    entry = revision.make_entry(user=user, fields=["title"])
    assert entry["by_id"] == str(user.id)
    assert entry["by_name"] == "组员A"
    assert entry["fields"] == ["title"]
    assert entry["summary"] == "改了 标题"
    # ISO 带时区
    stamp = datetime.fromisoformat(entry["at"])
    assert stamp.tzinfo is not None


def test_entry_falls_back_to_username_when_no_full_name() -> None:
    user = _FakeUser("")
    user.full_name = ""
    user.username = "member-a"
    entry = revision.make_entry(user=user, fields=["notes"])
    assert entry["by_name"] == "member-a"


def test_entry_time_is_utc_now() -> None:
    entry = revision.make_entry(user=_FakeUser(), fields=["title"])
    stamp = datetime.fromisoformat(entry["at"]).astimezone(timezone.utc)
    assert abs(datetime.now(timezone.utc) - stamp).total_seconds() < 60


# ---------------- append_revision ----------------


def test_append_keeps_time_order() -> None:
    """追加到末尾，保持时间正序（读的时候从后往前取）。"""
    rows = revision.append_revision(None, {"summary": "第一条"})
    rows = revision.append_revision(rows, {"summary": "第二条"})
    assert [r["summary"] for r in rows] == ["第一条", "第二条"]


def test_append_caps_at_max() -> None:
    """超过上限只留最近 N 条 —— 反复调参不能把响应体撑大。"""
    rows: list = []
    for i in range(revision.MAX_REVISIONS + 10):
        rows = revision.append_revision(rows, {"summary": f"第{i}条"})
    assert len(rows) == revision.MAX_REVISIONS
    # 留下的是最新的，最早那些被裁掉
    assert rows[-1]["summary"] == f"第{revision.MAX_REVISIONS + 9}条"
    assert rows[0]["summary"] == "第10条"


def test_append_accepts_none() -> None:
    """老记录 `revisions` 可能为 None（库里手工改过）→ 当空数组。"""
    assert len(revision.append_revision(None, {"summary": "x"})) == 1


# ---------------- to_display ----------------


def test_display_is_newest_first() -> None:
    rows = [{"summary": f"第{i}条"} for i in range(10)]
    shown = revision.to_display(rows, limit=3)
    assert [r["summary"] for r in shown] == ["第9条", "第8条", "第7条"]


def test_display_handles_empty() -> None:
    assert revision.to_display([], limit=5) == []
    assert revision.to_display(None, limit=5) == []


# ---------------- 接口 ----------------


def _create(client, headers, **patch) -> dict:
    r = client.post(
        "/api/v1/experiment-records",
        json={"title": "留痕测试", **patch},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_new_record_has_empty_revisions(client, make_user, bearer) -> None:
    user = make_user(email="rev-new@imut.edu.cn")
    body = _create(client, bearer(user))
    assert body["revisions"] == []


def test_patch_three_fields_gives_one_entry(client, make_user, bearer) -> None:
    """计划表的验收口径：改 3 个字段 → 1 条记录含 3 个字段名。"""
    user = make_user(email="rev-three@imut.edu.cn", full_name="组员A")
    headers = bearer(user)
    body = _create(client, headers)

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={
            "title": "改过的标题",
            "status": "running",
            "notes": "补了一条备注",
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    rows = r.json()["revisions"]
    assert len(rows) == 1
    assert rows[0]["fields"] == ["title", "status", "notes"]
    assert rows[0]["summary"] == "改了 标题、状态、备注"
    assert rows[0]["by_name"] == "组员A"


def test_patch_same_values_leaves_no_trace(client, make_user, bearer) -> None:
    """值是原样传回来的 —— 不该留痕。

    前端编辑弹窗会把所有字段照实 PATCH 一遍，这是最常见的一次请求。
    记下来的话「最近修改」会全是空记录。
    """
    user = make_user(email="rev-same@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers, conditions={"功率": 200}, metrics=[{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={
            "title": body["title"],
            "status": body["status"],
            "conditions": {"功率": 200},
            "metrics": [{"name": "致密度", "value": 99.2, "unit": "%"}],
        },
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["revisions"] == []


def test_conditions_key_order_leaves_no_trace(client, make_user, bearer) -> None:
    """键顺序变化不算改（前端对象序列化顺序不稳定）。"""
    user = make_user(email="rev-order@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers, conditions={"功率": 200, "速度": 800})

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"conditions": {"速度": 800, "功率": 200}},
        headers=headers,
    )
    assert r.json()["revisions"] == []


def test_only_metrics_change_does_not_mention_metrics_key(
    client, make_user, bearer
) -> None:
    """`metrics_key` 是派生字段，不能出现在留痕里。"""
    user = make_user(email="rev-key@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers, metrics=[{"name": "致密度", "value": 99.0, "unit": "%"}])

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"metrics": [{"name": "致密度", "value": 99.5, "unit": "%"}]},
        headers=headers,
    )
    fields = r.json()["revisions"][0]["fields"]
    assert fields == ["metrics"]
    assert "metrics_key" not in fields


def test_multiple_patches_stack_up(client, make_user, bearer) -> None:
    user = make_user(email="rev-stack@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    for title in ("第一改", "第二改"):
        client.patch(
            f"/api/v1/experiment-records/{body['id']}",
            json={"title": title},
            headers=headers,
        )

    rows = client.get(
        f"/api/v1/experiment-records/{body['id']}", headers=headers
    ).json()["revisions"]
    assert len(rows) == 2
    # 时间正序存储
    assert rows[0]["at"] <= rows[1]["at"]


def test_steps_change_is_recorded(client, make_user, bearer) -> None:
    """步骤走独立端点，也必须留痕（不在 update_record 的路径上）。"""
    user = make_user(email="rev-steps@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}/steps",
        json={"steps": [{"text": "备料"}]},
        headers=headers,
    )
    rows = r.json()["revisions"]
    assert len(rows) == 1
    assert rows[0]["fields"] == ["steps"]
    assert "执行步骤" in rows[0]["summary"]


def test_steps_unchanged_leaves_no_trace(client, make_user, bearer) -> None:
    """勾了再取消 —— 值回到原样，不该留两条痕。"""
    user = make_user(email="rev-steps-same@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    first = client.patch(
        f"/api/v1/experiment-records/{body['id']}/steps",
        json={"steps": [{"text": "备料", "done": False}]},
        headers=headers,
    ).json()
    step_id = first["steps"][0]["id"]

    # 再 PATCH 一遍完全相同的值
    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}/steps",
        json={"steps": [{"id": step_id, "text": "备料", "done": False}]},
        headers=headers,
    )
    # 只有第一次那一条
    assert len(r.json()["revisions"]) == 1


def test_sections_change_is_recorded(client, make_user, bearer) -> None:
    user = make_user(email="rev-sections@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"sections": [{"tab": "overview", "title": "目的", "type": "text", "content": {"text": "验证"}}]},
        headers=headers,
    )
    assert r.json()["revisions"][0]["fields"] == ["sections"]


def test_revisions_survive_other_edits(client, make_user, bearer) -> None:
    """改 A 字段不能把之前 B 字段的留痕冲掉（整份替换的风险点）。"""
    user = make_user(email="rev-keep@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    client.patch(
        f"/api/v1/experiment-records/{body['id']}", json={"title": "A"}, headers=headers
    )
    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}", json={"notes": "B"}, headers=headers
    )
    assert len(r.json()["revisions"]) == 2


def test_other_users_cannot_see_revisions(client, make_user, bearer) -> None:
    owner = make_user(email="rev-owner@imut.edu.cn")
    other = make_user(email="rev-other@imut.edu.cn")
    body = _create(client, bearer(owner), title="别人的记录")

    r = client.get(
        f"/api/v1/experiment-records/{body['id']}/revisions", headers=bearer(other)
    )
    assert r.status_code == 404


def test_revisions_endpoint_is_newest_first(client, make_user, bearer) -> None:
    user = make_user(email="rev-order-api@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)
    for title in ("一", "二", "三"):
        client.patch(
            f"/api/v1/experiment-records/{body['id']}", json={"title": title}, headers=headers
        )

    rows = client.get(
        f"/api/v1/experiment-records/{body['id']}/revisions", headers=headers
    ).json()
    assert len(rows) == 3
    assert rows[0]["at"] >= rows[-1]["at"]


def test_legacy_null_revisions_reads_as_list(client, db, make_user, bearer) -> None:
    """迁移前的存量行（revisions 为 NULL）读出来必须是 []。"""
    import uuid

    from app.models.experiment import ExperimentRecord

    user = make_user(email="rev-legacy@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    db.execute(
        ExperimentRecord.__table__.update()
        .where(ExperimentRecord.id == uuid.UUID(body["id"]))
        .values(revisions=None)
    )
    db.commit()

    r = client.get(f"/api/v1/experiment-records/{body['id']}", headers=headers)
    assert r.status_code == 200
    assert r.json()["revisions"] == []
