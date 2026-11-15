"""金融本体与建图分支的测试（2026-11-15 新增）。

## 为什么这批测试必须存在

加这套本体之前，`build_graph` 只认材料本体，金融文献抽出 **0 个实体**。
所以这里第一优先级的断言是「金融文献不再是 0」，而不是词表条数好看。

## 断言的写法

- 抽取类断言用**真实语料的原句**（中文标题、英文摘要片段），不用编的句子 ——
  编的句子只能证明正则能跑，证明不了词表贴合语料。
- 建图类断言检查**关系方向**（政策→结果而不是结果→政策），不只看条数。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.services.domain import finance_ontology as FO
from app.services.domain import graph as graph_service


# ------------------------------------------------------------------ 词表


def test_every_entity_type_has_terms():
    """七类实体词表都不能是空的，否则对应类型永远抽不出来。"""
    for entity_type, spec in FO.FINANCE_ONTOLOGY_STATS.items():
        assert spec > 0, f"{entity_type} 词表为空"


def test_alias_index_has_no_duplicate_across_types():
    """同一别名不能同时挂在两个类型下 —— 否则命中谁取决于遍历顺序，结果不稳定。"""
    seen: dict[str, str] = {}
    for entity_type, (index, _pattern) in FO.FINANCE_PATTERNS.items():
        for alias in index:
            if alias in seen and seen[alias] != entity_type:
                pytest.fail(f"别名「{alias}」同时属于 {seen[alias]} 与 {entity_type}")
            seen[alias] = entity_type


def test_short_ambiguous_words_are_not_bare_aliases():
    """`market` / `risk` 这类裸词不能当别名。

    不加限制的话，英文摘要里每个 market 都会被算成一次「市场」，
    实体提及数会虚高到没有意义。
    """
    banned = {"market", "risk", "firm", "bank", "policy", "regulation"}
    for entity_type, (index, _pattern) in FO.FINANCE_PATTERNS.items():
        for alias in index:
            assert alias not in banned, f"{entity_type} 用了裸词别名「{alias}」"


# ------------------------------------------------------------------ 抽取


@pytest.mark.parametrize(
    ("text", "entity_type", "expected"),
    [
        ("票据数字化能改善企业信息披露质量吗?", FO.ENTITY_POLICY, "票据市场统一"),
        ("基于上海票据交易所成立的准自然实验", FO.ENTITY_POLICY, "票据市场统一"),
        ("卖空机制能抑制上市公司违规吗?", FO.ENTITY_POLICY, "卖空机制"),
        ("资本市场开放能抑制上市公司违规吗?", FO.ENTITY_POLICY, "资本市场开放"),
        ("金融市场一体化建设与企业现金股利分配", FO.ENTITY_OUTCOME, "现金股利分配"),
        ("统一票据市场对企业投融资期限错配的影响研究", FO.ENTITY_OUTCOME, "投融资期限错配"),
        ("ESG 评级如何影响股价同步性?", FO.ENTITY_OUTCOME, "股价同步性"),
        ("政治关联和融资约束: 信息效应与资源效应", FO.ENTITY_OUTCOME, "融资约束"),
        ("政治关联和融资约束: 信息效应与资源效应", FO.ENTITY_MECHANISM, "信息效应"),
        ("控股股东侵占疑虑会造成融资约束吗?", FO.ENTITY_SUBJECT, "控股股东"),
        ("重点产业政策与企业信贷资金使用效率", FO.ENTITY_POLICY, "重点产业政策"),
        ("票据市场发展与稳就业", FO.ENTITY_MARKET, "票据市场"),
        ("因果推断经验研究中的中介效应与调节效应", FO.ENTITY_MECHANISM, "中介效应"),
        (
            "This article studies the role of financial market regulations in preventing corporate insolvency",
            FO.ENTITY_POLICY,
            "金融监管",
        ),
        ("MARKET RISK, CORPORATE GOVERNANCE AND THE REGULATION OF FINANCIAL FIRMS", FO.ENTITY_SUBJECT, "企业"),
        (
            "asset managers have typically sought to distribute a single range of investment funds",
            FO.ENTITY_SUBJECT,
            "机构投资者",
        ),
        ("we use a difference-in-differences design", FO.ENTITY_METHOD, "双重差分"),
    ],
)
def test_extracts_real_corpus_phrases(text: str, entity_type: str, expected: str) -> None:
    """真实语料里的原句必须能抽出对应实体。"""
    hits = graph_service._finance_hits(text)
    found = {spec.canonical for _s, _e, _surface, spec in hits.get(entity_type, [])}
    assert expected in found, f"「{text}」未抽出 {entity_type}:{expected}，实际 {found}"


def test_material_words_are_not_finance_entities():
    """材料词不能漏进金融抽取 —— 反之亦然，两套词表必须互不污染。"""
    hits = graph_service._finance_hits("激光功率 300 W，扫描速度 800 mm/s，出现球化与孔隙")
    assert hits == {}


# ------------------------------------------------------------------ 建图分流


def test_is_finance_document_uses_subject_tag_only() -> None:
    """判据只看学科标签：标签没有「金融经济」就是材料，不看标题像不像金融。"""
    finance = Document(title="票据市场", tags_text="|金融经济|")
    material = Document(title="票据市场", tags_text="|材料科学|")
    untagged = Document(title="票据市场", tags_text=None)

    assert graph_service._is_finance_document(finance) is True
    assert graph_service._is_finance_document(material) is False
    assert graph_service._is_finance_document(untagged) is False


def test_build_finance_document_creates_directional_relations(db: Session, make_document, make_user) -> None:
    """政策 → 结果的边方向必须是「政策在前」。

    方向反了图上会变成「企业违规影响票据市场统一」，语义完全颠倒。
    """
    document = make_document(
        owner=make_user(),
        title="票据数字化能改善企业信息披露质量吗?",
        tags=["金融经济"],
        abstract="本文以票据市场统一为准自然实验，检验其对企业信息披露质量的影响。",
    )
    builder = graph_service._GraphBuilder()
    graph_service._build_finance_document(db, builder, document)
    builder.flush_relations(db)
    db.flush()

    entities = {entity.canonical_name: entity for entity in db.scalars(select(graph_service.GraphEntity)).all()}
    assert "票据市场统一" in entities, "政策实体没建出来"
    assert entities["票据市场统一"].entity_type == FO.ENTITY_POLICY

    from app.models.domain import GraphRelation

    relations = list(db.scalars(select(GraphRelation)).all())
    assert relations, "一句话里政策与结果同现，却一条边都没建"

    # 断言具体三元组的方向：政策 → 结果，而不是反过来。
    # 只断言「有 affects」不够 —— 方向反了同样满足，但语义完全颠倒。
    triples = {
        (db.get(graph_service.GraphEntity, rel.subject_id).canonical_name, rel.predicate,
         db.get(graph_service.GraphEntity, rel.object_id).canonical_name)
        for rel in relations
    }
    assert ("票据市场统一", FO.PRED_AFFECTS, "信息披露质量") in triples, (
        f"缺「票据市场统一 --affects--> 信息披露质量」，实际 {sorted(triples)}"
    )
    # 反向边不能存在
    assert ("信息披露质量", FO.PRED_AFFECTS, "票据市场统一") not in triples


def test_same_sentence_only(db: Session, make_document, make_user) -> None:
    """跨句不连线：政策在第一句、结果在第二句时不该产生边。"""
    document = make_document(
        owner=make_user(),
        title="跨句测试",
        tags=["金融经济"],
        abstract="本文研究票据市场统一。企业违规是一个重要话题。",
    )
    builder = graph_service._GraphBuilder()
    graph_service._build_finance_document(db, builder, document)
    builder.flush_relations(db)
    db.flush()

    from app.models.domain import GraphRelation

    assert list(db.scalars(select(GraphRelation)).all()) == []


def test_long_sentence_is_skipped(db: Session, make_document, make_user) -> None:
    """实体过多的句子跳过 —— 否则会产生 n² 条无依据的边，图谱变毛球。"""
    crowded = "、".join(["票据市场统一", "企业违规", "信息披露质量", "融资约束", "创新产出", "企业绩效", "股价同步性", "代理成本", "金融监管"])
    document = make_document(
        owner=make_user(), title="长句", tags=["金融经济"], abstract=crowded + "。"
    )
    builder = graph_service._GraphBuilder()
    graph_service._build_finance_document(db, builder, document)
    builder.flush_relations(db)
    db.flush()

    from app.models.domain import GraphRelation

    assert list(db.scalars(select(GraphRelation)).all()) == []


def test_finance_entities_are_tagged_as_finance(db: Session, make_document, make_user) -> None:
    """实体 attributes 里要能认出是哪套本体，否则前端/i18n 无从区分。"""
    document = make_document(
        owner=make_user(),
        title="票据市场统一与企业违规", tags=["金融经济"], abstract="票据市场统一显著抑制企业违规。"
    )
    builder = graph_service._GraphBuilder()
    graph_service._build_finance_document(db, builder, document)
    db.flush()

    entities = list(db.scalars(select(graph_service.GraphEntity)).all())
    assert entities
    for entity in entities:
        assert entity.attributes.get("ontology") == "finance"
