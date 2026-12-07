"""实验记录结构化区块（B5-20）：四页签、系统块、表格对齐。

## 这一层要守的是什么

`sections` 是研究者真正写东西的地方（目的、操作、参数、现象）。它的错法都不报错：

1. **表格行与表头不等长** —— 渲染出来最后几列错位，数据本身看着没问题；
2. **`metrics` / `files` 被当成普通区块存副本** —— 出现两个真相，
   改了一处另一处不动，而没人知道哪份是准的；
3. **空块被落库** —— 打开记录看到一堆「文本」「数据表」的空壳，
   以为自己把内容写丢了；
4. **超长内容撑爆响应** —— 一个 2 万字的粘贴让整个列表接口变慢。

测试分三层：纯函数（`normalize_sections`）、接口（落库与越权）、
以及「系统块只有一个」这条不变式。
"""

from __future__ import annotations

import uuid

import pytest

from app.services.experiment_sections import (
    MAX_COLUMNS,
    MAX_SECTIONS,
    normalize_sections,
    sections_of_tab,
)


def _text(tab: str = "overview", text: str = "目的") -> dict:
    return {"tab": tab, "title": "目的", "type": "text", "content": {"text": text}}


# ---------------- 纯函数：基本形状 ----------------


def test_empty_input_gives_empty_list() -> None:
    assert normalize_sections(None) == []
    assert normalize_sections([]) == []


def test_keeps_order_and_fills_id() -> None:
    out = normalize_sections([_text("overview", "一"), _text("process", "二")])
    assert [item["content"]["text"] for item in out] == ["一", "二"]
    assert all(item["id"] for item in out)
    assert len({item["id"] for item in out}) == 2


def test_empty_title_falls_back_by_type() -> None:
    out = normalize_sections([{"type": "table", "tab": "process", "content": {}}])
    assert out[0]["title"] == "数据表"


def test_unknown_type_is_dropped_not_downgraded() -> None:
    """未知类型丢弃。回落成 text 会把一个表格悄悄变成一坨 JSON 文本。"""
    out = normalize_sections([{"type": "chart", "title": "x"}])
    assert out == []


def test_unknown_tab_falls_back_to_overview() -> None:
    out = normalize_sections([_text("nope")])
    assert out[0]["tab"] == "overview"


# ---------------- 纯函数：系统块 ----------------


def test_metrics_block_is_forced_to_results_tab() -> None:
    """模板写错分页时改归位，而不是丢掉整个指标区块。"""
    out = normalize_sections([{"type": "metrics", "tab": "overview", "title": "指标"}])
    assert out[0]["tab"] == "results"


def test_files_block_is_forced_to_files_tab() -> None:
    out = normalize_sections([{"type": "files", "tab": "results", "title": "附件"}])
    assert out[0]["tab"] == "files"


def test_system_block_keeps_only_one() -> None:
    """两个指标区块只是重复渲染同一份 metrics，没有意义。"""
    out = normalize_sections(
        [
            {"type": "metrics", "tab": "results", "title": "指标 A"},
            {"type": "metrics", "tab": "results", "title": "指标 B"},
        ]
    )
    assert len(out) == 1


def test_system_block_has_no_content_copied() -> None:
    """系统块不存副本 —— 存了就是第二份真相。"""
    out = normalize_sections(
        [
            {
                "type": "metrics",
                "tab": "results",
                "content": {"text": "不该保留", "rows": [["1"]]},
            }
        ]
    )
    assert out[0]["content"] == {"text": "", "columns": [], "rows": []}


# ---------------- 纯函数：表格对齐 ----------------


def test_table_rows_are_padded_to_header_length() -> None:
    """短行补空串 —— 否则渲染时最后几列错位。"""
    out = normalize_sections(
        [
            {
                "type": "table",
                "tab": "process",
                "content": {"columns": ["参数", "设定", "实测"], "rows": [["功率", "200"]]},
            }
        ]
    )
    assert out[0]["content"]["rows"] == [["功率", "200", ""]]


def test_table_long_rows_are_truncated_to_header_length() -> None:
    out = normalize_sections(
        [
            {
                "type": "table",
                "tab": "process",
                "content": {"columns": ["a", "b"], "rows": [["1", "2", "3", "4"]]},
            }
        ]
    )
    assert out[0]["content"]["rows"] == [["1", "2"]]


def test_table_keeps_fully_empty_rows() -> None:
    """空行也保留（2026-12-07 改口）。

    早先这里丢整行都空的，实测后果是「点＋行之后行马上消失」——
    用户以为加行按钮坏了。空行该由导出环节跳过，不该在写入路径上
    删掉用户刚建的结构。
    """
    out = normalize_sections(
        [
            {
                "type": "table",
                "tab": "process",
                "content": {"columns": ["a", "b"], "rows": [["", ""], ["1", ""]]},
            }
        ]
    )
    assert out[0]["content"]["rows"] == [["", ""], ["1", ""]]


def test_table_without_columns_gets_placeholder() -> None:
    """0 列表格渲染出来是空的，看着像区块坏了。"""
    out = normalize_sections([{"type": "table", "tab": "process", "content": {}}])
    assert out[0]["content"]["columns"] == ["列 1"]


def test_table_columns_are_capped() -> None:
    out = normalize_sections(
        [{"type": "table", "content": {"columns": [f"c{i}" for i in range(20)]}}]
    )
    assert len(out[0]["content"]["columns"]) == MAX_COLUMNS


def test_cell_none_becomes_empty_string_not_literal_none() -> None:
    """`str(None)` 会得到 "None" 并真的显示在表格里，用户以为填坏了。

    这一行只有一格且是 None → 清理后整行空 → 被丢掉（见 drop empty rows）。
    断言「没有 None 字面量」比断言「行还在」更贴近要守的东西。
    """
    out = normalize_sections(
        [{"type": "table", "content": {"columns": ["a"], "rows": [[None], ["x"]]}}]
    )
    assert out[0]["content"]["rows"] == [[""], ["x"]]
    assert "None" not in str(out)


# ---------------- 纯函数：限制与容错 ----------------


def test_text_is_trimmed_and_capped() -> None:
    out = normalize_sections([_text(text="  正文  "), _text(text="长" * 30000)])
    assert out[0]["content"]["text"] == "正文"
    assert len(out[1]["content"]["text"]) == 20000


def test_section_count_is_capped() -> None:
    items = [{"type": "text", "tab": "overview", "content": {"text": f"第{i}块"}} for i in range(MAX_SECTIONS + 10)]
    out = normalize_sections(items)
    assert len(out) == MAX_SECTIONS


def test_non_dict_items_are_skipped() -> None:
    out = normalize_sections([None, "x", 3, _text()])
    assert len(out) == 1


def test_duplicate_ids_are_replaced() -> None:
    """同一份 payload 撞 id 时换一个，否则前端 v-for key 重复、编辑串行。"""
    out = normalize_sections(
        [
            {"id": "same", "type": "text", "content": {"text": "甲"}},
            {"id": "same", "type": "text", "content": {"text": "乙"}},
        ]
    )
    assert out[0]["id"] != out[1]["id"]


def test_sections_of_tab_filters_and_keeps_order() -> None:
    sections = normalize_sections([_text("overview", "一"), _text("process", "二"), _text("overview", "三")])
    assert [item["content"]["text"] for item in sections_of_tab(sections, "overview")] == ["一", "三"]
    assert sections_of_tab(sections, "files") == []


# ---------------- 接口 ----------------


def _create(client, headers, **patch) -> dict:
    body = {"title": "结构化记录", **patch}
    r = client.post("/api/v1/experiment-records", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_new_record_has_empty_sections(client, make_user, bearer) -> None:
    user = make_user(email="sec-new@imut.edu.cn")
    body = _create(client, bearer(user))
    assert body["sections"] == []


def test_create_with_sections_writes_them(client, make_user, bearer) -> None:
    """新建时就能带模板区块（前端「套用模板」不必再发一次请求）。"""
    user = make_user(email="sec-create@imut.edu.cn")
    body = _create(
        client,
        bearer(user),
        sections=[
            {"tab": "overview", "title": "研究目的", "type": "text", "content": {"text": "验证致密度"}},
            {"tab": "results", "title": "实测指标", "type": "metrics"},
        ],
    )
    assert len(body["sections"]) == 2
    assert body["sections"][0]["content"]["text"] == "验证致密度"
    assert body["sections"][1]["tab"] == "results"


def test_patch_sections_replaces_whole_list(client, make_user, bearer) -> None:
    user = make_user(email="sec-patch@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers, sections=[_text("overview", "旧内容")])

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"sections": [_text("process", "新内容")]},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["sections"]) == 1
    assert r.json()["sections"][0]["tab"] == "process"


def test_patch_sections_does_not_touch_other_fields(client, make_user, bearer) -> None:
    """只改区块：标题、指标、条件一个都不能被顺手清掉。"""
    user = make_user(email="sec-keep@imut.edu.cn")
    headers = bearer(user)
    body = _create(
        client,
        headers,
        conditions={"设备": "SLM 280"},
        metrics=[{"name": "致密度", "value": 99.2, "unit": "%"}],
    )
    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"sections": [_text()]},
        headers=headers,
    )
    out = r.json()
    assert out["title"] == "结构化记录"
    assert out["conditions"] == {"设备": "SLM 280"}
    assert out["metrics"][0]["name"] == "致密度"


def test_patch_sections_on_other_users_record_is_404(client, make_user, bearer) -> None:
    owner = make_user(email="sec-owner@imut.edu.cn")
    intruder = make_user(email="sec-intruder@imut.edu.cn")
    body = _create(client, bearer(owner))

    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"sections": [_text()]},
        headers=bearer(intruder),
    )
    assert r.status_code == 404


def test_invalid_section_type_is_rejected_by_schema(client, make_user, bearer) -> None:
    """写入侧用 Literal 校验：类型写错直接 422，不留到渲染时才发现。"""
    user = make_user(email="sec-bad-type@imut.edu.cn")
    body = _create(client, bearer(user))
    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={"sections": [{"type": "chart", "title": "x"}]},
        headers=bearer(user),
    )
    assert r.status_code == 422


def test_too_many_sections_is_cropped_not_rejected(client, make_user, bearer) -> None:
    """超量裁掉而不是 422。

    422 会让一条「历史区块攒多了」的记录**再也存不回去** ——
    用户只是加了一块，却被告知整份请求非法，而界面上看不出是哪一块的问题。
    """
    user = make_user(email="sec-many@imut.edu.cn")
    body = _create(client, bearer(user))
    r = client.patch(
        f"/api/v1/experiment-records/{body['id']}",
        json={
            "sections": [
                {"type": "text", "tab": "overview", "content": {"text": f"第{i}块"}}
                for i in range(40)
            ]
        },
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["sections"]) == MAX_SECTIONS


def test_legacy_record_reads_sections_as_empty_list(client, db, make_user, bearer) -> None:
    """迁移前的存量行（sections 为 NULL）读出来必须是 []，否则前端 `.length` 崩。"""
    from app.models.experiment import ExperimentRecord

    user = make_user(email="sec-legacy@imut.edu.cn")
    headers = bearer(user)
    body = _create(client, headers)

    db.execute(
        ExperimentRecord.__table__.update()
        .where(ExperimentRecord.id == uuid.UUID(body["id"]))
        .values(sections=None)
    )
    db.commit()

    r = client.get(f"/api/v1/experiment-records/{body['id']}", headers=headers)
    assert r.status_code == 200
    assert r.json()["sections"] == []


def test_sections_survive_list_query(client, make_user, bearer) -> None:
    """列表也要带 sections：左栏「有几块」的角标不额外请求一次。"""
    user = make_user(email="sec-list@imut.edu.cn")
    headers = bearer(user)
    _create(client, headers, sections=[_text("overview", "列表里也要能看到")])

    r = client.get("/api/v1/experiment-records", headers=headers)
    assert r.status_code == 200
    assert r.json()["items"][0]["sections"][0]["content"]["text"] == "列表里也要能看到"
