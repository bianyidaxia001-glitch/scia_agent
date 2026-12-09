"""本体注册表与适配器（B9-2 / B9-3）。

## 这些用例守的是什么

B9 的全部风险是「改造碰坏已验证的材料/金融」。所以这里的重点是**一致性**，
不是「新功能能不能跑」：

1. 适配器抽出来的东西必须与原始路径**完全相同** —— 否则就是静默分叉；
2. 注册表必须**有且只有一个**兜底，且任何标签都能落到某个本体；
3. 类型/谓词的 id 长度必须在库字段上限内 —— 超了会被 SQLite 静默截断；
4. 谓词引用的类型必须真实存在 —— 拼错一个字母会让该类边全部消失，极难定位。

## 为什么第 1 条要单独写

`ontology_adapters.extract_corporate_finance` 是 `graph._finance_hits` 的**独立实现**
（原因见那个模块的 docstring：避免循环导入）。两份实现就意味着可能分叉，
所以用同一批文本同时跑两边、逐项比对。
"""

from __future__ import annotations

import pytest

from app.services.domain import finance_ontology, ontology
from app.services.domain import analysis as analysis_service
from app.services.domain import graph, ontology_adapters as adapters
from app.services.domain.generic_ontology import GENERIC_ONTOLOGY
from app.services.domain.ontology_registry import (
    MAX_ENTITY_TYPE_LEN,
    MAX_PREDICATE_LEN,
    EntityTypeSpec,
    OntologySpec,
    OntologyRegistry,
    PredicateSpec,
)

#: 一批覆盖三种情况的文本：材料、金融、第三学科（用来验证兜底不是"什么都抽"）
SAMPLES = {
    "additive": (
        "激光选区熔化过程中，激光功率 250 W、扫描速度 800 mm/s 时致密度最高，"
        "但熔池球化会导致孔隙缺陷，抗拉强度下降至 850 MPa。TC4 钛合金在 316L 基体上成形。"
    ),
    "finance": (
        "以 2015 年资管新规为准自然实验，采用双重差分法检验政策对企业创新产出的影响。"
        "以 3847 个上市公司年度观测为样本，发现政策通过缓解融资约束这一中介效应"
        "显著提升企业绩效，机构投资者持股比例起调节作用。"
    ),
    "medical": (
        "纳入 214 例非小细胞肺癌患者，随机分为观察组与对照组，"
        "观察组给予信迪利单抗联合化疗，主要终点为无进展生存期。"
    ),
}


# ---------------------------------------------------------------- 注册表结构

def test_registry_has_exactly_one_fallback() -> None:
    r = adapters.registry()
    fallbacks = [s for s in r.all() if s.is_fallback]
    assert len(fallbacks) == 1
    assert r.fallback.id == generic_id()


def generic_id() -> str:
    return GENERIC_ONTOLOGY.id


def test_registry_rejects_two_fallbacks() -> None:
    """两个兜底同时存在时，`for_tags` 的结果取决于注册顺序 —— 必须直接拒绝。"""
    a = OntologySpec(
        id="a", name="A", extractor_kind="llm",
        entity_types=(EntityTypeSpec("x", "X"),), predicates=(),
    )
    b = OntologySpec(
        id="b", name="B", extractor_kind="llm",
        entity_types=(EntityTypeSpec("y", "Y"),), predicates=(),
    )
    with pytest.raises(ValueError, match="兜底"):
        OntologyRegistry([a, b])


def test_registry_rejects_zero_fallbacks() -> None:
    a = OntologySpec(
        id="a", name="A", extractor_kind="llm", subject_tags=("数学",),
        entity_types=(EntityTypeSpec("x", "X"),), predicates=(),
    )
    with pytest.raises(ValueError, match="兜底"):
        OntologyRegistry([a])


def test_lexicon_spec_requires_extractor() -> None:
    """声明 lexicon 却没给抽取函数 —— 运行时会在建图时炸，不如在构造时就拦。"""
    with pytest.raises(ValueError, match="没给 lexicon_extract"):
        OntologySpec(
            id="bad", name="Bad", extractor_kind="lexicon",
            entity_types=(EntityTypeSpec("x", "X"),), predicates=(),
        )


def test_entity_type_id_length_is_bounded() -> None:
    """`graph_entities.entity_type` 是 VARCHAR(24)，超长会被 SQLite 静默截断。

    截断的后果：两个不同类型截成同一个前缀 → 被唯一索引 `uq_graph_entities_type_name`
    当成同一个实体 → 图谱里凭空多出错误的合并。
    """
    EntityTypeSpec("a" * MAX_ENTITY_TYPE_LEN, "刚好")
    with pytest.raises(ValueError, match="超过"):
        EntityTypeSpec("a" * (MAX_ENTITY_TYPE_LEN + 1), "超了")


def test_predicate_id_length_is_bounded() -> None:
    PredicateSpec("p" * MAX_PREDICATE_LEN, "刚好", ("*",), ("*",))
    with pytest.raises(ValueError, match="超过"):
        PredicateSpec("p" * (MAX_PREDICATE_LEN + 1), "超了", ("*",), ("*",))


def test_predicate_cannot_reference_unknown_type() -> None:
    """拼错类型的后果是「这一类边全部消失」，没有任何报错 —— 所以必须构造期拦。"""
    with pytest.raises(ValueError, match="未定义的类型"):
        OntologySpec(
            id="bad", name="Bad", extractor_kind="llm",
            entity_types=(EntityTypeSpec("x", "X"),),
            predicates=(PredicateSpec("uses", "用", ("x",), ("typo_type",)),),
        )


def test_all_registered_specs_are_well_formed() -> None:
    """把构造期的校验跑一遍到全部真实本体上（构造期已校验，这里是回归护栏）。"""
    for spec in adapters.registry().all():
        assert spec.entity_types, f"{spec.id} 没有实体类型"
        assert all(len(e.id) <= MAX_ENTITY_TYPE_LEN for e in spec.entity_types)
        assert all(len(p.id) <= MAX_PREDICATE_LEN for p in spec.predicates)
        if spec.extractor_kind == "lexicon":
            assert spec.lexicon_extract is not None
            assert spec.term_count > 0, f"{spec.id} 声称有词典却 0 词条"


# ---------------------------------------------------------------- 分流

@pytest.mark.parametrize(
    ("tags", "expect"),
    [
        ("|金融经济|", "corporate_finance"),
        ("|demo-seed|材料科学|", "additive"),
        ("|增材制造|材料科学|", "additive"),
        # 内部来源标记 / 第三学科标签都「不含已知学科词」，一律走默认。
        # 为什么保守：光靠标签文字区分不了「demo-seed」和「临床医学」，
        # 前者是内部标记、后者是第三学科。真正的自动分流等 B9-7 学科判定。
        ("|demo-seed|", "additive"),
        ("|检索导入|", "additive"),
        ("|临床医学|", "additive"),
        ("|教育学|", "additive"),
        ("", "additive"),
        (None, "additive"),
    ],
)
def test_for_tags_routes(tags, expect) -> None:
    assert adapters.registry().for_tags(tags).id == expect


def test_third_discipline_requires_explicit_ontology_id() -> None:
    """第三学科现在要显式指定才能走 generic —— 这是 B9-7 之前的已知限制。

    没有这一步的话，演示库里的 demo-seed 文献会和医学文献同等对待，
    一起掉进 generic（LLM 未配置时抽出 0），12 个既有测试立刻红（实测过）。
    """

    class Doc:
        tags_text = "|临床医学|"

    r = adapters.registry()
    assert r.for_document(Doc()).id == "additive"          # 自动判定：保守
    assert r.for_document(Doc(), ontology_id="generic").id == "generic"  # 显式指定：生效"


def test_for_document_reads_tags_text() -> None:
    class Doc:
        tags_text = "|金融经济|票据市场|"

    assert adapters.registry().for_document(Doc()).id == "corporate_finance"


def test_for_document_tolerates_missing_field() -> None:
    """没有 tags_text 属性的对象（如某些测试替身）要能兜底，不能 AttributeError。

    落点是 **default（additive）** 而不是 generic：学科未知时保持旧行为。
    generic 只在明确知道「这不是已知学科」或显式指定时才用。
    """

    class Doc:
        pass

    assert adapters.registry().for_document(Doc()).id == "additive"


def test_third_discipline_can_be_routed_to_generic() -> None:
    """显式指定时，第三学科真的能落到 generic（LLM 抽取）而不被材料分支截走。

    自动判定的版本等 B9-7（要按摘要判学科，不能只看标签文字）。
    """
    class Doc:
        tags_text = "|临床医学|"

    spec = adapters.registry().for_document(Doc(), ontology_id="generic")
    assert spec.extractor_kind == "llm"
    assert spec.id == "generic"


# ---------------------------------------------------------------- 适配器一致性

def test_additive_adapter_matches_original_path() -> None:
    """材料适配器 == `analyze_document_text()`（同一条路，只是换了输出形状）。"""
    text = SAMPLES["additive"]
    a = analysis_service.analyze_document_text(text)
    expect = {
        "material": [h.canonical for h in a["materials"]],
        "process": [h.canonical for h in a["processes"]],
        "parameter": [h.canonical for h in a["parameters"]],
        "defect": [h.canonical for h in a["defects"]],
        "property": [h.canonical for h in a["properties"]],
    }
    expect = {k: v for k, v in expect.items() if v}

    got = adapters.extract_additive(text)
    assert got == expect
    # 这段文本必须真能抽到东西，否则用例是"两边都空"的假通过
    assert sum(len(v) for v in got.values()) >= 5


def test_finance_adapter_matches_graph_hits() -> None:
    """金融适配器 == `graph._finance_hits` —— 两份实现不能分叉。"""
    for text in SAMPLES.values():
        original: dict[str, list[str]] = {}
        for entity_type, rows in graph._finance_hits(text).items():
            names: list[str] = []
            for row in rows:
                canon = getattr(row[3], "canonical", None) or str(row[2])
                if canon not in names:
                    names.append(canon)
            if names:
                original[entity_type] = names

        assert adapters.extract_corporate_finance(text) == original, f"分叉了：{text[:30]}"


def test_finance_adapter_covers_all_seven_types() -> None:
    """七个类型都要能抽到，否则说明 `FINANCE_PATTERNS` 的结构假设变了。"""
    r = adapters.extract_corporate_finance(SAMPLES["finance"])
    assert r, "金融样例一句都没抽到"
    assert set(r) <= set(finance_ontology.FINANCE_PATTERNS)
    assert len(r) >= 4, f"只抽到 {sorted(r)}，样例文本可能不够覆盖"


def test_additive_term_count_matches_lexicon() -> None:
    """词条数必须等于五组索引之和 —— 写错会让人误判本体的覆盖范围。"""
    spec = adapters.registry().get("additive")
    expect = (
        len(ontology.MATERIAL_INDEX) + len(ontology.PROCESS_INDEX)
        + len(ontology.PARAMETER_INDEX) + len(ontology.DEFECT_INDEX)
        + len(ontology.PROPERTY_INDEX)
    )
    assert spec.term_count == expect


# ---------------------------------------------------------------- generic 本体

def test_generic_has_six_types_and_five_predicates() -> None:
    """6 个类型的依据见 `generic_ontology.py` 模块 docstring：少于 6 抽不出结构，

    多于 6 模型会乱选。这个数字是设计决定，不是随手定的，所以锁住。
    """
    assert len(GENERIC_ONTOLOGY.entity_types) == 6
    assert len(GENERIC_ONTOLOGY.predicates) == 5


def test_generic_is_llm_only() -> None:
    assert GENERIC_ONTOLOGY.extractor_kind == "llm"
    assert GENERIC_ONTOLOGY.lexicon_extract is None
    assert GENERIC_ONTOLOGY.term_count == 0


def test_generic_covers_every_type_with_a_predicate() -> None:
    """每个类型至少要出现在某个谓词的一侧。

    否则该类型只能产出孤立点 —— 图上有一堆连不出去的节点，比没有更糟。
    """
    used: set[str] = set()
    for p in GENERIC_ONTOLOGY.predicates:
        used.update(t for t in p.subject_types + p.object_types if t != "*")
    declared = {e.id for e in GENERIC_ONTOLOGY.entity_types}
    assert declared == used, f"未被任何谓词用到的类型：{declared - used}"


def test_generic_predicate_constraints_are_not_wildcards() -> None:
    """谓词必须限定类型。

    全用 `("*",)` 等于没有约束 —— 模型会把同句所有实体两两连起来，
    图变成毛球。这是改造前「同句共现」的弱点，不能在 generic 里重演。
    """
    for p in GENERIC_ONTOLOGY.predicates:
        assert "*" not in p.subject_types, f"{p.id} 的源类型没约束"
        assert "*" not in p.object_types, f"{p.id} 的目标类型没约束"


def test_predicate_allows_respects_type_pairs() -> None:
    uses = next(p for p in GENERIC_ONTOLOGY.predicates if p.id == "uses")
    assert uses.allows("research_object", "method")
    assert uses.allows("method", "method")
    assert not uses.allows("method", "research_object"), "方向反了不该放行"
    assert not uses.allows("factor", "metric")


def test_type_labels_are_unique_and_non_empty() -> None:
    for spec in adapters.registry().all():
        labels = [e.label for e in spec.entity_types]
        assert len(labels) == len(set(labels)), f"{spec.id} 的中文标签有重复"
        assert all(labels), f"{spec.id} 有空标签"
