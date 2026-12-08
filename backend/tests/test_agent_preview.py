"""子 Agent 产出的可读摘要（B6-9，2026-12-08）。

## 这个文件守什么

提取器有**四条规则**（列表 / 长文本 / 指标 / 说明），实测 13 个 agent
的返回结构都落在这四类里。用例按规则分组，外加两类边界：

- **空产出要如实为空**（不编一段「执行成功」）；
- **奇怪结构不能崩**（handler 是可插拔的，摘要是展示层，没有让链路失败的权力）。

## 为什么断言「显示什么」而不是「提取了什么」

前端的渲染逻辑依赖这三块的具体形状（items 是短句、metrics 是键值对数组）。
只断言「items 非空」的话，提取器返回一个长句也会过 ——
而前端会把它当三条列表项渲染，看起来像三条重复的内容。
"""
from __future__ import annotations

import pytest

from app.services.agents.preview import (
    MAX_ITEMS,
    MAX_METRICS,
    MAX_TEXT_CHARS,
    preview_output,
)


# ---------------------------------------------------------------------------
# 一、列表型产出
# ---------------------------------------------------------------------------


def test_extracts_hits_as_titles():
    """检索命中：取前 3 条的标题。"""
    result = {
        "hit_count": 8,
        "hits": [
            {"title": "孔隙缺陷在线监测"},
            {"title": "残余应力中子衍射测量"},
            {"title": "扫描策略对致密度的影响"},
            {"title": "第四条不该出现"},
        ],
    }
    preview = preview_output(result)

    assert preview.items == [
        "孔隙缺陷在线监测",
        "残余应力中子衍射测量",
        "扫描策略对致密度的影响",
    ]
    assert len(preview.items) <= MAX_ITEMS


def test_item_priority_is_hits_before_citations():
    """`hits` 优先于 `citations`。

    ## 为什么顺序有意义

    问答类结果里两者都有：`hits` 是「检索到哪些片段」，
    `citations` 是「答复里引用了哪几篇」。摘要要回答「这一步做了什么」——
    检索命中比引用列表更靠前。
    """
    result = {
        "hits": [{"title": "命中甲"}],
        "citations": [{"title": "引用乙"}],
    }
    assert preview_output(result).items == ["命中甲"]


def test_empty_list_is_reported_as_zero():
    """空列表**不是「没有产出」**，是「检索了但没命中」。

    两者在界面上要区分：前者显示「没有可展示的产出」，
    后者显示「hits：0 条」。合并会让用户以为这一步根本没跑。
    """
    preview = preview_output({"hits": []})
    assert preview.items == ["hits：0 条"]
    assert not preview.is_empty()


def test_item_falls_back_to_text_field():
    """没有 title 时取 text / snippet（引用的常见形状）。"""
    preview = preview_output(
        {"citations": [{"text": "原文片段一句话"}, {"snippet": "摘要里的句子"}]}
    )
    assert preview.items == ["原文片段一句话", "摘要里的句子"]


def test_item_falls_back_to_key_names():
    """什么可读字段都没有时，把键名报出来 —— 至少能看出形状。"""
    preview = preview_output({"combinations": [{"laser_power": 200, "speed": 800}]})
    assert preview.items == ["{laser_power、speed}"]


def test_non_dict_items_are_stringified():
    preview = preview_output({"items": ["纯字符串条目"]})
    assert preview.items == ["纯字符串条目"]


# ---------------------------------------------------------------------------
# 二、长文本产出
# ---------------------------------------------------------------------------


def test_extracts_answer_text():
    preview = preview_output({"answer": "熔池辐射强度与孔隙率呈显著正相关。"})
    assert preview.text == "熔池辐射强度与孔隙率呈显著正相关。"


def test_long_text_is_truncated():
    preview = preview_output({"answer": "字" * 1000})
    assert len(preview.text) <= MAX_TEXT_CHARS
    assert preview.text.endswith("…")


def test_text_priority_answer_before_note():
    """`answer` 优先于 `note`。

    `note` 通常是「DOI 走 Crossref 官方 API」这类**交代性说明**，
    而 `answer` 才是这一步的正文。取错会让摘要变成一句免责声明。
    """
    preview = preview_output({"answer": "真正的答复", "note": "一句交代"})
    assert preview.text == "真正的答复"


def test_only_note_still_shows():
    """只有 note 时也展示 —— 它至少说明了这一步干了什么。"""
    preview = preview_output({"note": "阅读器支持 PDF 与 Markdown"})
    assert preview.text == "阅读器支持 PDF 与 Markdown"


# ---------------------------------------------------------------------------
# 三、指标
# ---------------------------------------------------------------------------


def test_collects_count_metrics_with_chinese_labels():
    preview = preview_output(
        {
            "document_count": 12,
            "citation_total": 30,
            "traceable_rate": 0.9333,
        }
    )
    assert preview.metrics == [
        ("文献", "12"),
        ("引用总数", "30"),
        ("可溯源率", "0.9"),
    ]


def test_score_prefix_is_collected():
    preview = preview_output({"score_total": 82.5, "score_novelty": 78})
    assert ("综合分", "82.5") in preview.metrics
    assert ("新颖度", "78") in preview.metrics


def test_metrics_skip_timing_fields():
    """`generation_ms` / `latency_ms` 不进指标区 —— 步骤行上已经显示了。

    重复占位会把真正有用的信息挤出去（指标最多 4 个）。
    """
    preview = preview_output({"generation_ms": 1200, "hit_count": 8})
    labels = [label for label, _ in preview.metrics]
    assert "生成耗时" not in labels
    assert "耗时" not in labels
    assert ("命中", "8") in preview.metrics


def test_metrics_cap_at_four():
    result = {f"k{i}_count": i for i in range(10)}
    preview = preview_output(result)
    assert len(preview.metrics) <= MAX_METRICS


def test_bool_metric_reads_as_yes_no():
    """`insufficient: false` 显示成「否」比「false」好读。"""
    preview = preview_output({"insufficient": False})
    assert preview.metrics == [("资料不足", "否")]


def test_unmapped_metric_keeps_original_key():
    """没收录的指标用原键名 —— 猜错比不翻更糟。

    「citation_traceable」若被猜成「引用总数」，用户看到的数字是对的
    但名字是错的，而他不会去核对。
    """
    preview = preview_output({"unknown_thing_count": 3})
    assert preview.metrics == [("unknown_thing_count", "3")]


def test_list_valued_metrics_are_skipped():
    """列表/字典型的值不当指标（`by_source_type: {...}` 塞不进一行）。"""
    preview = preview_output({"order_count": {"a": 1, "b": 2}, "hit_count": 5})
    labels = [label for label, _ in preview.metrics]
    assert "order_count" not in labels
    assert ("命中", "5") in preview.metrics


# ---------------------------------------------------------------------------
# 四、边界
# ---------------------------------------------------------------------------


def test_empty_result_is_empty_not_faked():
    """空结果 → 三块都空。**不编一段「执行成功」**。

    空产出本身是信息：说明这个 agent 只做了副作用（写库、发通知），
    不该假装它产出了什么。
    """
    preview = preview_output({})
    assert preview.is_empty()
    assert preview.items == []
    assert preview.text == ""
    assert preview.metrics == []


def test_non_dict_result_does_not_crash():
    """handler 返回 str / None 时不崩 —— 摘要是展示层，没有让链路失败的权力。"""
    assert preview_output("一段文本").text == "一段文本"
    assert preview_output(None).is_empty()
    assert preview_output([1, 2, 3]).is_empty() or preview_output([1, 2, 3]).text != ""


def test_as_dict_shape_matches_frontend_type():
    """`as_dict` 的形状要与前端 `AgentOutputPreview` 对得上。

    `metrics` 是 `[label, value]` 的列表而不是字典：JSON 对象的键顺序
    在 JS 里不保证，而指标要按声明顺序显示。
    """
    preview = preview_output({"hit_count": 3, "hits": [{"title": "A"}]})
    data = preview.as_dict()

    assert set(data) == {"items", "text", "metrics"}
    assert data["items"] == ["A"]
    assert data["metrics"] == [["命中", "3"]]
    assert isinstance(data["metrics"][0], list)
