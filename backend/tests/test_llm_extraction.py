"""LLM 通用抽取器（B9-4）。

## 测什么、不测什么

**不测**「模型抽得好不好」—— 那是模型能力，换模型就变，测了也没意义。

**测**「模型输出脏数据时系统怎么办」。这一层才是我们的代码：

- 类型越界 → 丢弃（否则图谱按类型聚合时散架）
- `quote` 找不到 → 丢弃（防幻觉的唯一硬手段）
- 关系端点不在实体表 → 丢弃（否则跨 chunk 拼出原文没有的关系）
- 谓词类型约束不符 → 丢弃（否则模型把同句实体两两连成毛球）
- 自环 → 丢弃
- JSON 破损 → 抛 `ExtractionError`，调用方跳过该 chunk

这些都是「不写就会出事、出事后很难查」的校验，所以用桩数据把每条都打一遍。
"""

from __future__ import annotations

import pytest

from app.services import llm
from app.services.domain import llm_extraction as le

#: 一段真实风格的原文。所有 quote 校验都拿它当 haystack。
TEXT = (
    "本研究以 3847 个上市公司年度观测为样本，采用双重差分法检验资管新规的效应。"
    "结果显示政策显著提升了企业创新产出，且融资约束在其中起中介作用。"
)


def _entity(name: str, etype: str, quote: str) -> dict:
    return {"name": name, "type": etype, "quote": quote}


def _rel(subj: str, pred: str, obj: str, quote: str, conf: float = 0.9) -> dict:
    return {"subject": subj, "predicate": pred, "object": obj, "quote": quote, "confidence": conf}


# ---------------------------------------------------------------- 正常路径

def test_parses_valid_payload() -> None:
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "3847 个上市公司年度观测"),
            _entity("双重差分法", "method", "采用双重差分法"),
            _entity("企业创新产出", "metric", "企业创新产出"),
        ],
        "relations": [
            _rel("双重差分法", "measures", "企业创新产出", "采用双重差分法检验资管新规的效应"),
        ],
    }
    out = le.parse_extraction(payload, TEXT)
    assert [e.name for e in out.entities] == ["上市公司", "双重差分法", "企业创新产出"]
    assert len(out.relations) == 1
    assert out.relations[0].confidence == pytest.approx(0.9)
    assert out.dropped == {}


def test_confidence_is_clamped() -> None:
    payload = {
        "entities": [_entity("上市公司", "research_object", "上市公司")],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert out.entities

    # 越界的 confidence 被夹到 [0,1]，而不是原样落库
    payload2 = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("双重差分法", "method", "双重差分法"),
        ],
        "relations": [_rel("双重差分法", "uses", "上市公司", "双重差分法", 9.9)],
    }
    out2 = le.parse_extraction(payload2, TEXT)
    assert all(0.0 <= r.confidence <= 1.0 for r in out2.relations)


# ---------------------------------------------------------------- 类型白名单

def test_unknown_entity_type_is_dropped() -> None:
    """模型自创类型必须丢弃，不能映射到最接近的 —— 映射会让两类混在一起，且无声。"""
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("资管新规", "policy", "资管新规"),        # policy 不在 generic 的 6 类里
        ],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert [e.name for e in out.entities] == ["上市公司"]
    assert any("类型越界" in k for k in out.dropped)


def test_unknown_predicate_is_dropped() -> None:
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("双重差分法", "method", "双重差分法"),
        ],
        "relations": [_rel("双重差分法", "has_value", "上市公司", "双重差分法")],  # 材料谓词
    }
    out = le.parse_extraction(payload, TEXT)
    assert out.relations == []
    assert any("谓词越界" in k for k in out.dropped)


# ---------------------------------------------------------------- quote 校验

def test_entity_with_missing_quote_is_dropped() -> None:
    """防幻觉核心：quote 在原文里找不到 = 模型编的。"""
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("量子计算", "method", "量子计算用于加速求解"),   # 原文没有
        ],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert [e.name for e in out.entities] == ["上市公司"]
    assert "quote 在原文中找不到" in out.dropped


def test_quote_shorter_than_minimum_is_dropped() -> None:
    """太短的 quote（如「研究」）无法据此回溯，等于没有依据。"""
    payload = {"entities": [_entity("研究", "method", "研究")], "relations": []}
    out = le.parse_extraction(payload, TEXT)
    assert out.entities == []


def test_quote_tolerates_collapsed_whitespace() -> None:
    """模型常把连续空格压成一个 —— 这是无害的格式差异，不该丢。"""
    payload = {
        "entities": [_entity("上市公司", "research_object", "3847个上市公司年度观测")],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert len(out.entities) == 1


def test_quote_tolerates_trailing_punctuation() -> None:
    """模型偶尔漏掉末尾标点 —— 去掉首尾标点后再比一次。"""
    payload = {"entities": [_entity("上市公司", "research_object", "上市公司年度观测")], "relations": []}
    out = le.parse_extraction(payload, TEXT)
    assert len(out.entities) == 1


def test_relation_with_missing_quote_is_dropped() -> None:
    """关系 quote 也要校验。

    用**合法类型对**（method → metric）来测，否则会先被类型约束拦下，
    测不到 quote 那一层（第一版就是这样假通过的）。
    """
    payload = {
        "entities": [
            _entity("双重差分法", "method", "双重差分法"),
            _entity("企业创新产出", "metric", "企业创新产出"),
        ],
        "relations": [_rel("双重差分法", "measures", "企业创新产出", "两者存在密切关系")],
    }
    out = le.parse_extraction(payload, TEXT)
    assert out.relations == []
    assert "关系 quote 在原文中找不到" in out.dropped


# ---------------------------------------------------------------- 关系结构约束

def test_relation_endpoint_must_be_extracted_entity() -> None:
    """端点不在本 chunk 的实体表里 → 丢弃。

    放开这条会让跨 chunk 拼接出原文没有的关系：chunk1 抽到 A，
    chunk2 抽到 B，模型在 chunk2 里说「A 影响 B」，但 A 根本不在 chunk2 的原文里。
    """
    payload = {
        "entities": [_entity("双重差分法", "method", "双重差分法")],
        "relations": [_rel("双重差分法", "measures", "企业创新产出", "检验资管新规的效应")],
    }
    out = le.parse_extraction(payload, TEXT)
    assert out.relations == []
    assert "关系端点不在实体表里" in out.dropped


def test_self_loop_is_dropped() -> None:
    payload = {
        "entities": [_entity("双重差分法", "method", "双重差分法")],
        "relations": [_rel("双重差分法", "uses", "双重差分法", "双重差分法")],
    }
    out = le.parse_extraction(payload, TEXT)
    assert out.relations == []
    assert "自环" in out.dropped


def test_predicate_type_constraint_is_enforced() -> None:
    """`measures` 的源类型只能是 method/data/research_object，目标只能是 metric。

    这里 `双重差分法 → 上市公司`（method → research_object）不符合约束，必须丢。
    没有这条校验，模型会把同句所有实体两两连起来。
    """
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("双重差分法", "method", "双重差分法"),
            _entity("企业创新产出", "metric", "企业创新产出"),
        ],
        "relations": [
            _rel("双重差分法", "measures", "上市公司", "采用双重差分法检验"),   # 不符
            _rel("双重差分法", "measures", "企业创新产出", "企业创新产出"),      # 符合
        ],
    }
    out = le.parse_extraction(payload, TEXT)
    assert [r.object for r in out.relations] == ["企业创新产出"]
    assert any(k.startswith("类型不符") for k in out.dropped)


# ---------------------------------------------------------------- 脏输入

def test_malformed_payload_shapes_do_not_crash() -> None:
    """模型返回的各种畸形结构都不能让程序崩 —— 只会得到空结果。"""
    for bad in ({}, {"entities": None}, {"entities": "x"}, {"entities": [1, 2]},
                {"entities": [], "relations": "y"}, {"entities": [{}]}):
        out = le.parse_extraction(bad, TEXT)          # type: ignore[arg-type]
        assert out.entities == []
        assert out.relations == []


def test_duplicate_entity_name_kept_once() -> None:
    payload = {
        "entities": [
            _entity("上市公司", "research_object", "上市公司"),
            _entity("上市公司", "research_object", "上市公司年度观测"),
        ],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert len(out.entities) == 1


def test_entity_cap_truncates() -> None:
    """上限截断而不是无限累积 —— 否则一段文本能产出上百个实体，图无法看。"""
    payload = {
        "entities": [
            _entity(f"实体{i}", "method", "双重差分法") for i in range(le.MAX_ENTITIES_PER_CHUNK + 5)
        ],
        "relations": [],
    }
    out = le.parse_extraction(payload, TEXT)
    assert len(out.entities) == le.MAX_ENTITIES_PER_CHUNK
    assert "实体数超上限" in out.dropped


# ---------------------------------------------------------------- 调用层

def test_extract_chunk_returns_empty_for_blank_text() -> None:
    """空文本不该浪费一次模型调用。"""
    assert le.extract_chunk(title="t", chunk="   ").entities == []


def test_extract_chunk_wraps_llm_error(monkeypatch) -> None:
    """模型报错要包成 ExtractionError，调用方才知道「这是可跳过的单 chunk 失败」。"""
    def _boom(**kwargs):
        raise llm.LLMError("模型未配置")

    monkeypatch.setattr(le.llm, "chat_json", _boom)
    with pytest.raises(le.ExtractionError, match="模型调用失败"):
        le.extract_chunk(title="t", chunk=TEXT)


def test_extract_chunk_wraps_unexpected_error(monkeypatch) -> None:
    """非 LLMError 的意外异常也要收口 —— 否则会穿透到建图主循环，整篇失败。"""
    def _boom(**kwargs):
        raise RuntimeError("解析炸了")

    monkeypatch.setattr(le.llm, "chat_json", _boom)
    with pytest.raises(le.ExtractionError, match="抽取异常"):
        le.extract_chunk(title="t", chunk=TEXT)


def test_extract_chunk_passes_temperature_zero(monkeypatch) -> None:
    """温度必须是 0：抽取要可复现，同一篇文献跑两次得同结果。"""
    captured: dict = {}

    def _stub(**kwargs):
        captured.update(kwargs)
        return {"entities": [], "relations": []}, "stub-model"

    monkeypatch.setattr(le.llm, "chat_json", _stub)
    le.extract_chunk(title="标题", chunk=TEXT)
    assert captured["temperature"] == 0.0
    assert "标题" in captured["user"]
    assert TEXT in captured["user"]


# ---------------------------------------------------------------- 提示词

def test_system_prompt_injects_types_from_code() -> None:
    """类型与谓词清单只能有一个来源（代码），md 里不许复制一份。

    复制了就会分叉：改了 `generic_ontology.py` 忘了改 md，
    模型按旧类型抽，全部被白名单丢弃，症状是「抽取结果为空」但没有报错。
    """
    text = le._system_prompt()
    for e in le.ENTITY_TYPES:
        assert e.id in text, f"实体类型 {e.id} 没注入到提示词"
        assert e.label in text
    for p in le.GENERIC_ONTOLOGY.predicates:
        assert p.id in text, f"谓词 {p.id} 没注入到提示词"
    # 占位符不能残留
    assert "{type_lines}" not in text
    assert "{predicate_lines}" not in text
