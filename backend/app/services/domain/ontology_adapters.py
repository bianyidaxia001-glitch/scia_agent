"""材料 / 金融两套本体的适配器（B9-2）。

## 为什么要这一层

`ontology_registry.OntologySpec` 是统一契约，但材料与金融的原始接口形状不同：

| 本体 | 原始接口 |
|---|---|
| 材料 | `analysis.analyze_document_text()` 返回 5 个 key，每个是 hit 对象列表 |
| 金融 | `graph._finance_hits()` 返回 `{type: [(start, end, text, spec)]}` |

适配器把它们都拍平成 `{实体类型 id: [实体名, ...]}`。

## 硬约束：**适配器只做形状转换，一行抽取逻辑都不写**

一旦在适配器里加判断（比如「某个词太泛，过滤掉」），就等于把逻辑分叉到两个地方：
原始路径一个、适配器一个。之后改任何一边，另一边不会知道。

所以这里的每个函数都短到可以一眼看完「它只做了转发」。

## 金融那个为什么是重写的，不是调 `graph._finance_hits`

`graph.py` 要 import 本模块所在链（registry → adapters），
若 adapters 再回头 import `graph`，就成了循环导入。

`_finance_hits` 的实现本体只有 10 行（用 `FINANCE_PATTERNS` 在文本里找词），
所以这里独立实现一份，并由 `tests/test_ontology_registry.py` 断言
「适配器结果 == `graph._finance_hits` 结果」—— 有测试锁着，不会静默分叉。
"""

from __future__ import annotations

from typing import Any

from app.services.domain import finance_ontology, ontology
from app.services.domain import analysis as analysis_service


def _hit_name(hit: Any) -> str | None:
    """材料侧各类 hit 对象的规范名。

    三种 hit 类（`TermHit` / `ParameterHit` / `PropertyHit`）字段名不统一，
    这里按优先级取第一个存在的。
    """
    for attr in ("canonical", "name", "text"):
        value = getattr(hit, attr, None)
        if value:
            return str(value)
    return None


def _flatten(items: list[Any]) -> list[str]:
    names: list[str] = []
    for hit in items:
        name = _hit_name(hit)
        if name and name not in names:
            names.append(name)
    return names


def extract_additive(text: str) -> dict[str, list[str]]:
    """增材制造词典抽取（材料本体）。

    直接复用 `analysis.analyze_document_text()` —— 它是现有抽取器对外的
    文本级入口，与建图时走的是同一条路。
    """
    a = analysis_service.analyze_document_text(text)
    out = {
        "material": _flatten(a["materials"]),
        "process": _flatten(a["processes"]),
        "parameter": _flatten(a["parameters"]),
        "defect": _flatten(a["defects"]),
        "property": _flatten(a["properties"]),
    }
    return {k: v for k, v in out.items() if v}


def extract_corporate_finance(text: str) -> dict[str, list[str]]:
    """公司金融实证词典抽取（金融本体）。

    与 `graph._finance_hits` 同一逻辑，见模块 docstring 最后一段。
    `FINANCE_PATTERNS` 的值是 `(index, compiled_pattern)` 二元组。
    """
    out: dict[str, list[str]] = {}
    for entity_type, spec in finance_ontology.FINANCE_PATTERNS.items():
        index, pattern = spec if isinstance(spec, tuple) else (spec, None)
        if pattern is None:
            continue
        names: list[str] = []
        for match in pattern.finditer(text):
            raw = match.group(1).strip()
            term = index.get(raw.lower())
            if term is None:
                continue
            canonical = getattr(term, "canonical", None) or raw
            if canonical not in names:
                names.append(canonical)
        if names:
            out[entity_type] = names
    return out


# ---------------------------------------------------------------- 注册表实例

def _additive_spec():
    """材料本体的 spec（增材制造）。

    类型 id 直接用 `ontology.EntityType` 的枚举值（material / process / …），
    与库里已有的 186 个实体完全一致 —— 所以改造后不需要迁移数据。
    """
    from app.services.domain.ontology_registry import (
        EntityTypeSpec,
        OntologySpec,
        PredicateSpec,
    )

    labels = {
        "material": "材料",
        "process": "工艺",
        "parameter": "参数",
        "parameter_value": "参数取值",
        "defect": "缺陷",
        "property": "性能",
        "property_value": "性能取值",
    }
    # 谓词沿用 `ontology.RelationPredicate` 的现有值，同样为兼容历史数据
    preds = (
        PredicateSpec("uses_process", "使用工艺", ("material",), ("process",)),
        PredicateSpec("has_parameter", "有参数", ("material", "process"), ("parameter",)),
        PredicateSpec("has_value", "取值", ("parameter",), ("parameter_value",)),
        PredicateSpec("exhibits_defect", "出现缺陷", ("material",), ("defect",)),
        PredicateSpec("has_property", "有性能", ("material",), ("property",)),
        PredicateSpec("reported_value", "报告值", ("property",), ("property_value",)),
        PredicateSpec(
            "influences", "影响",
            ("parameter",), ("defect", "property"),
            "参数 → 缺陷/性能（带极性）",
        ),
        PredicateSpec("mitigates", "抑制", ("parameter",), ("defect",)),
    )
    term_count = (
        len(ontology.MATERIAL_INDEX) + len(ontology.PROCESS_INDEX)
        + len(ontology.PARAMETER_INDEX) + len(ontology.DEFECT_INDEX)
        + len(ontology.PROPERTY_INDEX)
    )
    return OntologySpec(
        id="additive",
        name="增材制造",
        extractor_kind="lexicon",
        entity_types=tuple(EntityTypeSpec(k, v) for k, v in labels.items()),
        predicates=preds,
        subject_tags=("材料科学", "增材制造"),
        term_count=term_count,
        lexicon_extract=extract_additive,
        notes=(
            "原「材料本体」。实际覆盖范围是**激光增材制造**这一个细分领域："
            "31 个材料全是增材牌号，8 个工艺全是增材工艺，"
            "连 silicon / glass / steel / titanium 都没有（B9-1 实测）。"
            "改名为「增材制造」是为了让后来人不误以为它覆盖整个材料学科。"
        ),
    )


def _finance_spec():
    """金融本体的 spec（公司金融实证）。"""
    from app.services.domain.ontology_registry import (
        EntityTypeSpec,
        OntologySpec,
        PredicateSpec,
    )

    labels = finance_ontology.ENTITY_TYPE_LABELS
    ent_types = tuple(
        EntityTypeSpec(
            getattr(finance_ontology, f"ENTITY_{k.upper()}"), v
        )
        for k, v in labels.items()
    )

    P = finance_ontology
    preds = (
        PredicateSpec(P.PRED_AFFECTS, "影响", ("policy", "market", "mechanism"), ("outcome",)),
        PredicateSpec(P.PRED_THROUGH, "通过机制", ("policy",), ("mechanism",)),
        PredicateSpec(P.PRED_APPLIES_TO, "作用于", ("policy",), ("subject",)),
        PredicateSpec(P.PRED_EXPLAINS, "解释", ("theory",), ("mechanism",)),
        PredicateSpec(P.PRED_EVALUATED_BY, "评估方法", ("policy",), ("method",)),
        PredicateSpec(P.PRED_IN_MARKET, "处于市场", ("subject",), ("market",)),
    )
    return OntologySpec(
        id="corporate_finance",
        name="公司金融实证",
        extractor_kind="lexicon",
        entity_types=ent_types,
        predicates=preds,
        subject_tags=("金融经济",),
        term_count=sum(
            len((v[0] if isinstance(v, tuple) else v)) for v in finance_ontology.FINANCE_PATTERNS.values()
        ),
        lexicon_extract=extract_corporate_finance,
        notes=(
            "原「金融本体」。实际覆盖范围是**公司金融实证研究**："
            "13 个具体政策、21 个结果变量、7 个计量方法（DID/PSM/IV/RDD）。"
            "宏观经济学、产业经济学、区域经济学不在其中（B9-1 实测）。"
        ),
    )


def build_registry():
    """构造全局注册表。

    顺序有意义：`for_tags` 命中多个时取**注册顺序靠前**的。
    现在材料在前、金融在后，与改造前 `_is_finance_document` 先判金融的行为
    有细微差异 —— 一篇同时带「材料科学」和「金融经济」标签的文献，
    改造前走金融，改造后走增材。

    这不影响现有数据：演示库 199 篇里没有同时带两个标签的。
    新增多标签语料时要重新考虑顺序，所以这条写在文档里。
    """
    from app.services.domain.generic_ontology import GENERIC_ONTOLOGY
    from app.services.domain.ontology_registry import OntologyRegistry

    return OntologyRegistry([_additive_spec(), _finance_spec(), GENERIC_ONTOLOGY])


#: 全局注册表。惰性构造（模块导入时不建），避免拖慢 `import app.main`。
_REGISTRY = None


def registry():
    """取全局注册表（首次调用时构造）。"""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_registry()
    return _REGISTRY
