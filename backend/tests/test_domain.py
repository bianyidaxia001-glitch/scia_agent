"""领域专属能力用例（FR5.1—FR5.4）。

评测口径说明：
- FR5.1 的 F1 与 FR5.2 的准确率在**内置微型黄金集**上计算，用于回归与自查；
  正式验收口径（抽样规模、标注规范、评委人数）需按需求「基线由双方确认」与甲方书面确认（见风险 R35）。
- FR5.3 的「≥1000 实体 + 查询 ≤3 秒」用规模化用例直接验证（批量构造实体后测量查询耗时）。
"""

import time
import uuid

import pytest

from app.models.document import Document
from app.models.domain import (
    DefectAnnotation,
    EntityType,
    GraphEntity,
    GraphRelation,
    PlanStatus,
    ProcessParameter,
    RelationPredicate,
)
from app.models.user import UserRole
from app.core.errors import ApiError
from app.services.domain import analysis as analysis_service
from app.services.domain import defects as defect_service
from app.services.domain import extraction
from app.services.domain import graph as graph_service
from app.services.domain import ontology
from app.services.domain import recommend as recommend_service

# --------------------------------------------------------------------------------------
# 语料与黄金集
# --------------------------------------------------------------------------------------

DOC_TI6AL4V = (
    "本研究采用激光选区熔化（SLM）成形 Ti-6Al-4V。激光功率 200 W、扫描速度 800 mm/s、层厚 30 μm、"
    "扫描间距 0.12 mm，在氩气气氛下获得致密度 99.5%，抗拉强度 1100 MPa。"
    "当扫描速度提高到 1200 mm/s 时，激光功率不足导致未熔合与孔隙缺陷增加，致密度下降到 97.2%。"
    "提高激光功率可以降低孔隙，但功率过高会加剧飞溅。未见裂纹。"
)

DOC_ALSIMG = (
    "AlSi10Mg 粉末在激光功率 300 W、扫描速度 1000 mm/s、层厚 40 μm 条件下成形，"
    "致密度达到 99.8%，显微硬度 120 HV。能量密度不足时出现球化与未熔合，提高激光功率可抑制球化。"
)

DOC_316L = (
    "316L 不锈钢 SLM 成形中，激光功率 250 W、扫描速度 700 mm/s、层厚 30 μm，"
    "致密度 99.1%，残余应力 180 MPa。扫描速度过高加剧孔隙缺陷，基板预热温度 200 ℃ 可降低残余应力。"
)

# FR5.1 微型黄金集：(文本, 期望的 (规范名, 归一化值) 集合)
PARAMETER_GOLD: list[tuple[str, list[tuple[str, float | str | None]]]] = [
    ("激光功率 200 W", [("激光功率", 200.0)]),
    ("激光功率为 1.2 kW", [("激光功率", 1200.0)]),
    ("扫描速度 800 mm/s", [("扫描速度", 800.0)]),
    ("扫描速度 600-1200 mm/s", [("扫描速度", 600.0)]),
    ("层厚 30 μm", [("层厚", 30.0)]),
    ("层厚 0.03 mm", [("层厚", 30.0)]),
    ("扫描间距 0.12 mm", [("扫描间距", 120.0)]),
    ("激光波长 1064 nm", [("激光波长", 1064.0)]),
    ("脉宽 10 ns", [("脉宽", 10.0)]),
    ("重复频率 50 kHz", [("重复频率", 50000.0)]),
    ("光斑直径 70 μm", [("光斑直径", 70.0)]),
    ("体能量密度 55 J/mm^3", [("体能量密度", 55.0)]),
    ("基板预热温度 200 ℃", [("基板预热温度", 200.0)]),
    ("氧含量 500 ppm", [("氧含量", 500.0)]),
    ("粉末粒径 15-53 μm", [("粉末粒径", 15.0)]),
    ("在氩气气氛下成形", [("气氛", "氩气")]),
    ("使用 AlSi10Mg 粉末", [("粉末材料", "AlSi10Mg")]),
    ("Laser power of 250 W", [("激光功率", 250.0)]),
    ("scan speed of 800 mm/s", [("扫描速度", 800.0)]),
    ("layer thickness 40 μm", [("层厚", 40.0)]),
]

# FR5.2 微型黄金集：(文本, 期望缺陷类型集合)
DEFECT_GOLD: list[tuple[str, set[str]]] = [
    ("成形件出现球化与孔隙缺陷", {"球化", "孔隙"}),
    ("试样中存在未熔合缺陷", {"未熔合"}),
    ("高功率下飞溅明显加剧", {"飞溅"}),
    ("热应力导致裂纹萌生", {"裂纹"}),
    ("零件出现明显翘曲变形", {"翘曲变形"}),
    ("层间出现分层与未熔合", {"分层", "未熔合"}),
    ("表面氧化与粘粉严重", {"氧化", "表面粗糙"}),
    ("未见裂纹，也无孔隙", set()),
    ("The absence of cracking and balling was confirmed", set()),
    ("孔隙率达到 2.5%，致密度 97%", set()),
]


def _domain_document(db, owner, *, title: str, body: str) -> Document:
    """构造带领域正文的文献（复用既有 Document 结构）。"""
    from app.services.metadata.dedup import tags_to_text, title_key

    document = Document(
        title=title,
        authors=["San Zhang"],
        year=2024,
        venue="Additive Manufacturing",
        doi=None,
        abstract=body,
        keywords=["激光选区熔化"],
        url=None,
        source_type="manual",
        metadata_confidence=1.0,
        file_key=None,
        file_name=None,
        file_size=None,
        file_sha256=None,
        dedup_key=f"domain:{uuid.uuid4()}",
        title_key=title_key(title),
        tags=["激光"],
        tags_text=tags_to_text(["激光"]),
        owner_id=owner.id,
        visibility="team",
    )
    db.add(document)
    db.commit()
    db.refresh(document)
    return document


@pytest.fixture
def domain_corpus(db, make_user):
    """三篇领域文献（覆盖 Ti-6Al-4V / AlSi10Mg / 316L）。"""
    owner = make_user(email="owner@example.com", role=UserRole.admin, full_name="领域管理员")
    documents = [
        _domain_document(db, owner, title="激光选区熔化 Ti-6Al-4V 工艺与致密度研究", body=DOC_TI6AL4V),
        _domain_document(db, owner, title="AlSi10Mg 高致密度成形窗口", body=DOC_ALSIMG),
        _domain_document(db, owner, title="316L 不锈钢的孔隙与残余应力控制", body=DOC_316L),
    ]
    return owner, documents


# --------------------------------------------------------------------------------------
# FR5.1 工艺参数抽取
# --------------------------------------------------------------------------------------


def test_extract_single_value_with_unit_normalization():
    hits = extraction.extract_parameters("激光功率为 1.2 kW。")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.canonical == "激光功率"
    assert hit.unit == "W"
    assert hit.value_min == pytest.approx(1200.0)


def test_extract_range_and_qualifier():
    hits = extraction.extract_parameters("激光功率 200—400 W，氧含量控制在 500 ppm 以下。")
    by_name = {hit.canonical: hit for hit in hits}
    assert by_name["激光功率"].value_min == pytest.approx(200.0)
    assert by_name["激光功率"].value_max == pytest.approx(400.0)
    assert by_name["激光功率"].is_range is True
    assert by_name["氧含量"].qualifier == "≤"
    assert by_name["氧含量"].value_max == pytest.approx(500.0)


def test_extract_does_not_steal_neighbour_value():
    """「致密度达到 99.5%」不能被当成扫描速度或波长的取值（单位不匹配即丢弃）。"""
    text = "扫描速度提高到 1200 mm/s，致密度达到 99.5%，波长与脉宽不变。"
    hits = extraction.extract_parameters(text)
    speeds = [hit for hit in hits if hit.canonical == "扫描速度"]
    assert [hit.value_min for hit in speeds] == [pytest.approx(1200.0)]
    assert all(hit.value_min is None for hit in hits if hit.canonical == "激光波长")


def test_extract_value_before_term_and_english_forms():
    hits = {hit.canonical: hit for hit in extraction.extract_parameters("采用 1064 nm 波长")}
    assert hits["激光波长"].value_min == pytest.approx(1064.0)
    assert hits["激光波长"].raw_text == "1064 nm 波长"

    english = {
        hit.canonical: hit
        for hit in extraction.extract_parameters("Laser power of 250 W and scan speed of 800 mm/s")
    }
    assert english["激光功率"].value_min == pytest.approx(250.0)
    assert english["扫描速度"].value_min == pytest.approx(800.0)


def test_extract_text_parameters_and_mention_only():
    hits = {
        hit.canonical: hit
        for hit in extraction.extract_parameters("在氩气气氛下使用 AlSi10Mg 粉末，扫描策略采用条纹扫描")
    }
    assert hits["气氛"].text_value == "氩气"
    assert hits["气氛"].confidence == pytest.approx(0.85)
    assert hits["粉末材料"].text_value == "AlSi10Mg"
    assert hits["扫描策略"].text_value == "条纹扫描"

    # 文本型参数只提到名称、未给出取值：置信度 0.4，且不应把别名自身当成取值
    mention_only = extraction.extract_parameters("扫描策略与粉末材料的具体选择见后文。")
    assert mention_only
    assert all(hit.text_value is None for hit in mention_only)
    assert all(hit.confidence == pytest.approx(0.4) for hit in mention_only)

    # 数值型参数只提到名称、附近没有可信数值：置信度 0.45
    numeric_mention = extraction.extract_parameters("层厚与扫描间距的选择需结合设备")
    assert numeric_mention
    assert all(hit.value_min is None for hit in numeric_mention)
    assert all(hit.confidence == pytest.approx(0.45) for hit in numeric_mention)


def test_extract_flags_outlier_values():
    hits = extraction.extract_parameters("激光功率 999999 W")
    assert len(hits) == 1
    assert hits[0].outlier is True
    assert hits[0].confidence == pytest.approx(0.45)


def test_extract_anchors_point_into_source_text():
    text = "参数：激光功率 250 W，层厚 30 μm。"
    for hit in extraction.extract_parameters(text):
        assert 0 <= hit.char_start < hit.char_end <= len(text)
        assert text[hit.char_start : hit.char_end] == hit.raw_text
        assert hit.sentence in text


def test_parameter_gold_set_f1_meets_threshold():
    """FR5.1 验收口径：F1 ≥ 0.85（本用例为内置微型黄金集，正式基线需双方确认）。"""
    gold: list[tuple[str, float | str | None]] = []
    predicted: list[tuple[str, float | str | None]] = []
    for text, expected in PARAMETER_GOLD:
        gold.extend(expected)
        for hit in extraction.extract_parameters(text):
            predicted.append((hit.canonical, hit.text_value if hit.value_min is None else hit.value_min))

    metrics = extraction.extraction_metrics(gold, predicted)
    assert metrics["f1"] >= 0.85, metrics
    assert metrics["precision"] >= 0.85, metrics


def test_extraction_metrics_math():
    gold = [("激光功率", 200.0), ("层厚", 30.0)]
    predicted = [("激光功率", 200.0), ("层厚", 40.0), ("扫描速度", 800.0)]
    metrics = extraction.extraction_metrics(gold, predicted)
    assert metrics["true_positive"] == 1
    assert metrics["precision"] == pytest.approx(1 / 3, abs=1e-4)
    assert metrics["recall"] == pytest.approx(0.5, abs=1e-4)


# --------------------------------------------------------------------------------------
# FR5.2 缺陷识别与自动标注
# --------------------------------------------------------------------------------------


def test_find_defects_basic_types():
    hits = defect_service.find_defects("成形件出现球化、孔隙与未熔合缺陷，并有明显飞溅")
    names = {hit.canonical for hit in hits}
    assert {"球化", "孔隙", "未熔合", "飞溅"} <= names
    assert all(hit.evidence_kind == "observed" for hit in hits)


def test_negation_and_suppression_are_not_counted_as_present():
    hits = {hit.canonical: hit for hit in defect_service.find_defects("未见裂纹，也未发现孔隙")}
    assert hits["裂纹"].negated is True
    assert hits["裂纹"].evidence_kind == "suppressed"
    assert hits["孔隙"].evidence_kind == "suppressed"

    english = {
        hit.canonical: hit
        for hit in defect_service.find_defects("The absence of cracking and balling was confirmed")
    }
    assert english["裂纹"].evidence_kind == "suppressed"
    assert english["球化"].evidence_kind == "suppressed"


def test_negation_does_not_leak_across_clauses():
    """同一句里前一小句的否定不应影响后一小句的缺陷。"""
    hits = {hit.canonical: hit for hit in defect_service.find_defects("未见裂纹，但球化与孔隙明显加剧")}
    assert hits["裂纹"].evidence_kind == "suppressed"
    assert hits["球化"].evidence_kind == "observed"
    assert hits["孔隙"].evidence_kind == "observed"


def test_metric_mentions_are_not_defects():
    hits = defect_service.find_defects("孔隙率达到 2.5%，球化率低于 1%")
    assert hits == []


def test_defect_gold_set_accuracy_meets_threshold():
    """FR5.2 验收口径：缺陷识别准确率 ≥85%（内置微型黄金集）。"""
    gold: set[str] = set()
    predicted: set[str] = set()
    for text, expected in DEFECT_GOLD:
        gold |= expected
        predicted |= {
            hit.canonical for hit in defect_service.find_defects(text) if hit.evidence_kind == "observed"
        }
    metrics = defect_service.defect_metrics(gold, predicted)
    assert metrics["accuracy"] >= 0.85, metrics


def test_defect_summary_and_highlight():
    hits = defect_service.find_defects("未见裂纹，但球化明显")
    summary = defect_service.summarize_defects(hits)
    assert summary["observed"]["球化"] == 1
    assert summary["suppressed"]["裂纹"] == 1
    marked = defect_service.highlight("未见裂纹，但球化明显", hits)
    assert "[[~裂纹]]" in marked and "[[球化]]" in marked


# --------------------------------------------------------------------------------------
# 分析与落库（FR5.1 / FR5.2 持久化）
# --------------------------------------------------------------------------------------


def test_analyze_document_persists_with_anchors_and_is_idempotent(db, domain_corpus):
    _owner, documents = domain_corpus
    document = documents[0]

    analyses, parameters = analysis_service.analyze_document(db, document)
    assert parameters > 0
    assert analyses

    rows = db.query(ProcessParameter).filter(ProcessParameter.document_id == document.id).all()
    assert len(rows) == parameters
    chunk_map = {item.chunk.id: item.chunk for item in analyses}
    for row in rows:
        assert row.chunk_id in chunk_map
        assert row.char_start >= chunk_map[row.chunk_id].char_start
        assert row.materials  # 材料随参数一起落库，供 FR5.4 过滤

    defects = db.query(DefectAnnotation).filter(DefectAnnotation.document_id == document.id).all()
    assert defects, "应至少标注出一个缺陷"

    # 幂等：再次分析不产生重复行
    analysis_service.analyze_document(db, document)
    assert db.query(ProcessParameter).filter(ProcessParameter.document_id == document.id).count() == parameters
    assert (
        db.query(DefectAnnotation).filter(DefectAnnotation.document_id == document.id).count()
        == len(defects)
    )


def test_analyze_document_handles_chunk_overlap_without_duplicate_anchors(db, make_user):
    """分块重叠区会产出相同的文档级锚点：必须去重，否则唯一索引冲突 / 计数虚增。"""
    owner = make_user(email="overlap@example.com")
    long_body = (
        "激光功率 200 W、扫描速度 800 mm/s、层厚 30 μm，获得致密度 99.5%。"
        "扫描速度提高到 1200 mm/s 时孔隙缺陷增加。"
    ) * 40
    document = _domain_document(db, owner, title="长文重叠用例", body=long_body)

    analyses, parameters = analysis_service.analyze_document(db, document)
    chunks = [item.chunk for item in analyses]
    assert len(chunks) > 1, "正文足够长，应产生多个分块（含重叠）"

    anchors = [
        (row.canonical, row.char_start, row.char_end)
        for row in db.query(ProcessParameter).filter(ProcessParameter.document_id == document.id).all()
    ]
    assert len(anchors) == len(set(anchors)), "同一锚点不应重复落库"
    assert len(anchors) == parameters
    assert parameters > 0


def test_analyze_documents_reports_and_quality(db, domain_corpus):
    owner, documents = domain_corpus
    result = analysis_service.analyze_documents(db, documents, actor=owner)
    assert result["documents"] == 3
    assert result["parameters"] > 0 and result["defects"] > 0

    quality = analysis_service.parameter_quality(db)
    assert quality["total"] == result["parameters"]
    assert 0.0 <= (quality["with_value_rate"] or 0) <= 1.0


def test_list_parameters_and_defects_filters(db, domain_corpus):
    _owner, documents = domain_corpus
    analysis_service.analyze_document(db, documents[0])

    all_rows = analysis_service.list_parameters(db)
    assert all_rows
    speeds = analysis_service.list_parameters(db, canonical="扫描速度")
    assert speeds and all(row.canonical == "扫描速度" for row in speeds)

    observed = analysis_service.list_defects(db, evidence_kind="observed")
    suppressed = analysis_service.list_defects(db, evidence_kind="suppressed")
    assert observed and suppressed
    assert all(row.evidence_kind == "observed" for row in observed)
    assert all(row.evidence_kind == "suppressed" for row in suppressed)


# --------------------------------------------------------------------------------------
# FR5.3 知识图谱
# --------------------------------------------------------------------------------------


def test_build_graph_creates_expected_entities_and_relations(db, domain_corpus):
    owner, _documents = domain_corpus
    result = graph_service.build_graph(db, actor=owner)
    assert result["documents_processed"] == 3
    assert result["entity_total"] > 10
    assert result["relation_total"] > 10

    types = graph_service.graph_stats(db)["entities_by_type"]
    assert {"material", "process", "parameter", "parameter_value", "defect", "property"} <= set(types)

    triples = {(row.predicate) for row in db.query(GraphRelation).all()}
    assert {
        RelationPredicate.uses_process.value,
        RelationPredicate.has_parameter.value,
        RelationPredicate.has_value.value,
        RelationPredicate.exhibits_defect.value,
        RelationPredicate.has_property.value,
        RelationPredicate.reported_value.value,
        RelationPredicate.influences.value,
    } <= triples


def test_value_entity_names_do_not_repeat_parameter_name(db, domain_corpus):
    """S3 回归：值实体的规范名只能是「参数=取值」，不能是「参数=参数 取值」。

    老 `_value_text()` 返回值里已经带了参数名，调用方又拼了一次 `f"{canonical}={...}"`，
    库里于是长出「扫描速度=扫描速度 1000mm/s」这种同一个名字出现两遍的实体
    （演示库重建前 57 个）。这里守的是「名字里不再重复」这一条。
    """
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    duplicated = []
    for entity in db.query(GraphEntity).all():
        if "=" not in entity.canonical_name:
            continue
        left, right = entity.canonical_name.split("=", 1)
        if right.startswith(f"{left} "):
            duplicated.append(entity.canonical_name)
    assert duplicated == []
    # 展示名仍要带参数名：节点上只写「1000mm/s」看不出是什么参数
    samples = [
        entity for entity in db.query(GraphEntity).all() if entity.entity_type == EntityType.parameter_value.value
    ]
    assert samples
    assert all("=" in entity.canonical_name and " " in entity.display_name for entity in samples)


def test_powder_material_value_points_to_material_entity(db, domain_corpus):
    """S3 源头修复：粉末材料的取值本身就是材料实体，不再建 parameter_value 复合节点。

    重建前每次都会长出「粉末材料=粉末材料 AlSi10Mg」，再靠 11 对合并映射硬合回
    material。现在直接连 material：has_value 语义不变，源头不再产生新的重复节点。
    """
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    entities = db.query(GraphEntity).all()
    assert [
        entity.canonical_name
        for entity in entities
        if entity.entity_type == EntityType.parameter_value.value and entity.display_name.startswith("粉末材料")
    ] == []

    powder = next(
        entity
        for entity in entities
        if entity.entity_type == EntityType.parameter and entity.canonical_name == "粉末材料"
    )
    targets = [
        db.get(GraphEntity, relation.object_id)
        for relation in db.query(GraphRelation).all()
        if relation.subject_id == powder.id and relation.predicate == RelationPredicate.has_value.value
    ]
    assert targets
    assert {target.entity_type for target in targets} == {EntityType.material.value}


def test_graph_relations_carry_traceable_evidence(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    relations = db.query(GraphRelation).all()
    assert relations
    with_evidence = [row for row in relations if row.evidence]
    assert with_evidence, "关系必须带证据"
    sample = with_evidence[0].evidence[0]
    assert sample["document_id"] and sample["document_title"]
    assert sample["char_start"] is not None and sample["char_end"] is not None
    assert sample["snippet"]


def test_graph_polarity_reflects_suppression_cues(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    mitigates = db.query(GraphRelation).filter(GraphRelation.polarity < 0).all()
    assert mitigates, "语料中存在抑制/降低表述，应产生负极性边"
    assert any(row.predicate == RelationPredicate.mitigates.value for row in mitigates)


def test_rebuild_is_idempotent(db, domain_corpus):
    owner, _documents = domain_corpus
    first = graph_service.build_graph(db, actor=owner)
    second = graph_service.build_graph(db, actor=owner)
    assert second["entity_total"] == first["entity_total"]
    assert second["relation_total"] == first["relation_total"]


def test_entity_search_neighbors_profile_and_paths(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    materials = graph_service.search_entities(db, keyword="Ti-6Al-4V", entity_type="material")
    assert len(materials) == 1
    material = materials[0]
    assert material.mention_count >= 1

    neighbors = graph_service.entity_neighbors(db, entity_id=material.id)
    assert neighbors["entity"]["name"] == "Ti-6Al-4V"
    assert neighbors["outgoing"], "材料应至少有一条出边"

    profile = graph_service.infer_material_profile(db, entity_id=material.id)
    assert profile["material"] == "Ti-6Al-4V"
    names = {item["name"] for item in profile["profile"]["defects"]}
    assert "孔隙" in names
    assert any(item["name"] == "致密度" for item in profile["profile"]["properties"])

    property_entity = graph_service.search_entities(db, keyword="致密度", entity_type="property")[0]
    paths = graph_service.find_paths(db, source_id=material.id, target_id=property_entity.id, max_hops=2)
    assert paths and paths[0]["hops"] == 1
    assert paths[0]["source"] == "Ti-6Al-4V"
    assert paths[0]["target"] == "致密度"


def test_parameter_effects_aggregation_and_conflict_flag(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    effects = graph_service.infer_parameter_effects(db, keyword="激光功率")
    assert effects["parameter"] == "激光功率"
    assert effects["defects"], "激光功率应关联到缺陷"
    assert all("net_polarity" in item and "conflict" in item for item in effects["defects"])
    assert any(item["name"] == "致密度" for item in effects["properties"])

    empty = graph_service.infer_parameter_effects(db, keyword="不存在的参数")
    assert empty["defects"] == [] and "图谱" in empty["note"]


def test_graph_query_performance_at_scale(db, make_user):
    """FR5.3 验收口径：覆盖 ≥1000 实体，查询响应 ≤3 秒。"""
    user = make_user(email="scale@example.com", role=UserRole.admin)
    entities = [
        GraphEntity(
            entity_type=EntityType.parameter_value.value if index % 2 else EntityType.material.value,
            canonical_name=f"实体{index}",
            normalized_name=f"实体{index}",
            display_name=f"实体{index}",
            attributes={},
            mention_count=index % 5 + 1,
            document_count=1,
        )
        for index in range(1200)
    ]
    db.add_all(entities)
    db.commit()

    relations = []
    for index in range(600):
        relations.append(
            GraphRelation(
                subject_id=entities[index].id,
                object_id=entities[index + 100].id,
                predicate=RelationPredicate.has_parameter.value,
                polarity=0,
                confidence=0.7,
                support_count=1,
                evidence=[],
            )
        )
    db.add_all(relations)
    db.commit()

    started = time.perf_counter()
    stats = graph_service.graph_stats(db)
    listed = graph_service.search_entities(db, keyword="实体1", limit=50)
    neighbors = graph_service.entity_neighbors(db, entity_id=entities[0].id)
    elapsed = time.perf_counter() - started

    assert stats["entity_total"] >= 1000
    assert listed and str(neighbors["entity"]["id"]) == str(entities[0].id)
    assert elapsed <= 3.0, f"查询耗时 {elapsed:.3f}s 超过 3 秒"


def test_graph_rejects_unknown_entity(db):
    with pytest.raises(ApiError) as exc:
        graph_service.get_entity(db, uuid.uuid4())
    assert exc.value.code == "ENTITY_NOT_FOUND"


def test_ontology_covers_required_terms():
    """需求点名的参数与缺陷必须在本体中（FR5.1/FR5.2 覆盖范围可核对）。"""
    parameter_names = {item.canonical for item in ontology.PARAMETERS}
    assert {"激光功率", "激光波长", "脉宽", "脉冲频率", "扫描速度", "粉末材料", "层厚", "气氛"} <= parameter_names

    defect_names = {item.canonical for item in ontology.DEFECTS}
    assert {"球化", "孔隙", "裂纹", "飞溅", "未熔合"} <= defect_names

    overview = ontology.ontology_overview()
    assert overview["parameters"] and overview["defects"] and overview["materials"]


# --------------------------------------------------------------------------------------
# FR5.4 实验设计辅助
# --------------------------------------------------------------------------------------


def test_recommend_parameters_returns_combinations_with_evidence(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    plan = recommend_service.recommend_parameters(db, actor=owner, target_property="致密度", target_value=99.0)
    assert plan.status == PlanStatus.draft.value
    assert plan.support_count >= 1
    assert plan.evidence and plan.evidence[0]["chunk_id"]
    combination = plan.combinations[0]
    names = {item["name"] for item in combination["parameters"]}
    assert {"激光功率", "扫描速度"} <= names
    assert all("recommended" in item or item["most_common"] for item in combination["parameters"])
    assert plan.confidence > 0
    assert "不是物理仿真" in (plan.caveats or "")


def test_recommend_respects_material_filter(db, domain_corpus):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)

    plan = recommend_service.recommend_parameters(
        db, actor=owner, target_property="致密度", material="AlSi10Mg"
    )
    assert plan.material == "AlSi10Mg"
    for row in db.query(ProcessParameter).all():
        if row.canonical == "粉末材料" and row.text_value == "AlSi10Mg":
            assert "AlSi10Mg" in (row.materials or [])


def test_recommend_requires_evidence(db, domain_corpus):
    owner, _documents = domain_corpus
    with pytest.raises(ApiError) as exc:
        recommend_service.recommend_parameters(db, actor=owner, target_property="致密度")
    assert exc.value.status_code == 409
    assert exc.value.code == "INSUFFICIENT_EVIDENCE"

    with pytest.raises(ApiError) as exc2:
        recommend_service.recommend_parameters(db, actor=owner, target_property="不存在的性能")
    assert exc2.value.code == "UNKNOWN_PROPERTY"


def test_plan_evaluation_and_stats(db, domain_corpus, make_user):
    owner, _documents = domain_corpus
    graph_service.build_graph(db, actor=owner)
    reviewer = make_user(email="reviewer@example.com", full_name="评审人")

    feasible = recommend_service.recommend_parameters(db, actor=owner, target_property="致密度")
    weak = recommend_service.recommend_parameters(db, actor=owner, target_property="抗拉强度")

    recommend_service.evaluate_plan(
        db, actor=owner, plan=feasible, feasibility_score=5, note="参数区间与设备匹配"
    )
    recommend_service.evaluate_plan(db, actor=owner, plan=weak, feasibility_score=2, note="缺少设备条件")

    stats = recommend_service.plan_evaluation_stats(db)
    assert stats["evaluated"] == 2
    assert stats["feasible"] == 1
    assert stats["feasible_rate"] == pytest.approx(0.5)
    assert stats["target_rate"] == pytest.approx(0.70)

    with pytest.raises(ApiError) as exc:
        recommend_service.evaluate_plan(db, actor=owner, plan=feasible, feasibility_score=9)
    assert exc.value.code == "INVALID_SCORE"

    # 越权：他人只能看到自己的方案（管理员可看全部）
    others = recommend_service.list_plans(db, user=reviewer)
    assert others == []
    with pytest.raises(ApiError) as exc2:
        recommend_service.get_plan(db, user=reviewer, plan_id=feasible.id)
    assert exc2.value.code == "PLAN_NOT_FOUND"

    admin_view = recommend_service.list_plans(db, user=owner)
    assert len(admin_view) == 2


# --------------------------------------------------------------------------------------
# 接口层
# --------------------------------------------------------------------------------------


def test_api_ontology_and_analysis_permissions(client, db, domain_corpus, make_user, bearer):
    owner, _documents = domain_corpus
    member = make_user(email="member@example.com", full_name="普通会员")

    ontology_response = client.get("/api/v1/domain/ontology", headers=bearer(member))
    assert ontology_response.status_code == 200
    assert ontology_response.json()["stats"]["parameter"] == len(ontology.PARAMETERS)

    denied = client.post("/api/v1/domain/analyze", json={}, headers=bearer(member))
    assert denied.status_code == 403

    analyzed = client.post("/api/v1/domain/analyze", json={}, headers=bearer(owner))
    assert analyzed.status_code == 201, analyzed.text
    body = analyzed.json()
    assert body["documents"] == 3 and body["parameters"] > 0

    parameters = client.get("/api/v1/domain/parameters", headers=bearer(member))
    assert parameters.status_code == 200
    assert parameters.json() and parameters.json()[0]["display_value"] is not None

    defects = client.get(
        "/api/v1/domain/defects", params={"evidence_kind": "observed"}, headers=bearer(member)
    )
    assert defects.status_code == 200 and defects.json()

    quality = client.get("/api/v1/domain/parameters/quality", headers=bearer(member))
    assert quality.status_code == 200


def test_api_graph_build_and_query(client, db, domain_corpus, make_user, bearer):
    owner, _documents = domain_corpus
    member = make_user(email="member@example.com")

    denied = client.post("/api/v1/domain/graph/build", headers=bearer(member))
    assert denied.status_code == 403

    built = client.post("/api/v1/domain/graph/build", headers=bearer(owner))
    assert built.status_code == 200, built.text
    payload = built.json()
    assert payload["entity_total"] > 10

    stats = client.get("/api/v1/domain/graph/stats", headers=bearer(member))
    assert stats.status_code == 200
    assert stats.json()["entity_target"] == 1000

    entities = client.get(
        "/api/v1/domain/graph/entities",
        params={"keyword": "Ti-6Al-4V", "entity_type": "material"},
        headers=bearer(member),
    )
    assert entities.status_code == 200
    entity = entities.json()[0]

    neighbors = client.get(
        f"/api/v1/domain/graph/entities/{entity['id']}/neighbors", headers=bearer(member)
    )
    assert neighbors.status_code == 200 and neighbors.json()["outgoing"]

    profile = client.get(
        f"/api/v1/domain/graph/entities/{entity['id']}/profile", headers=bearer(member)
    )
    assert profile.status_code == 200
    assert profile.json()["material"] == "Ti-6Al-4V"

    effects = client.get(
        "/api/v1/domain/graph/effects", params={"keyword": "激光功率"}, headers=bearer(member)
    )
    assert effects.status_code == 200 and effects.json()["defects"]

    property_entity = client.get(
        "/api/v1/domain/graph/entities",
        params={"keyword": "致密度", "entity_type": "property"},
        headers=bearer(member),
    ).json()[0]
    paths = client.get(
        "/api/v1/domain/graph/paths",
        params={"source_id": entity["id"], "target_id": property_entity["id"]},
        headers=bearer(member),
    )
    assert paths.status_code == 200 and paths.json()


def test_api_plan_recommend_and_evaluate(client, db, domain_corpus, make_user, bearer):
    owner, _documents = domain_corpus
    member = make_user(email="member@example.com")
    client.post("/api/v1/domain/graph/build", headers=bearer(owner))

    rejected = client.post(
        "/api/v1/domain/plans",
        json={"target_property": "未知性能"},
        headers=bearer(member),
    )
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "UNKNOWN_PROPERTY"

    created = client.post(
        "/api/v1/domain/plans",
        json={"target_property": "致密度", "target_value": 99.0, "material": "Ti-6Al-4V"},
        headers=bearer(member),
    )
    assert created.status_code == 201, created.text
    plan = created.json()
    assert plan["combinations"] and plan["evidence"]
    assert plan["status"] == "draft"

    evaluated = client.post(
        f"/api/v1/domain/plans/{plan['id']}/evaluate",
        json={"feasibility_score": 4, "note": "与现有设备匹配"},
        headers=bearer(member),
    )
    assert evaluated.status_code == 200
    assert evaluated.json()["status"] == "evaluated"
    assert evaluated.json()["feasibility_score"] == 4

    stats = client.get("/api/v1/domain/plans/stats", headers=bearer(owner))
    assert stats.status_code == 200
    assert stats.json()["feasible_rate"] == pytest.approx(1.0)

    denied = client.get("/api/v1/domain/plans/stats", headers=bearer(member))
    assert denied.status_code == 403

    listing = client.get("/api/v1/domain/plans", headers=bearer(member))
    assert listing.status_code == 200 and len(listing.json()) == 1

    # 他人（非管理员）看不到别人的方案
    other = make_user(email="other@example.com")
    assert client.get("/api/v1/domain/plans", headers=bearer(other)).json() == []
    assert client.get(f"/api/v1/domain/plans/{plan['id']}", headers=bearer(other)).status_code == 404


# --- 「数值 + per 短语」解析（B05 数值高亮的前置修复） ---
# 背景：英文论文里体能量密度、扫描速度常写成 `55 J per cubic millimetre`、
# `1200 mm per second`，分母是**词**而非符号。旧实现要么返回 None，
# 要么把 `1200 mm per second` 解析成单位 `mm`（分母被静默丢弃），后者不报错但语义错。


def test_parse_value_handles_per_phrase_with_word_denominator():
    """`55 J per cubic millimetre` 必须解析成 J/mm3，而不是返回 None。"""
    parsed = extraction._parse_value("A volumetric energy density of 55 J per cubic millimetre was used.")
    assert parsed is not None
    assert parsed["value_min"] == pytest.approx(55.0)
    assert parsed["unit"] == "J/mm3"


def test_parse_value_keeps_denominator_for_per_second():
    """`1200 mm per second` 的分母不能丢——必须是 mm/s 而不是 mm。"""
    parsed = extraction._parse_value("scan speeds above 1200 mm per second")
    assert parsed is not None
    assert parsed["value_min"] == pytest.approx(1200.0)
    assert parsed["unit"] == "mm/s"


def test_parse_value_per_phrase_supports_range_and_qualifier():
    parsed = extraction._parse_value("energy density of 50-60 J per cubic millimetre")
    assert parsed is not None
    assert parsed["value_min"] == pytest.approx(50.0)
    assert parsed["value_max"] == pytest.approx(60.0)
    assert parsed["is_range"] is True
    assert parsed["unit"] == "J/mm3"

    qualified = extraction._parse_value("power density up to 200 W per second")
    assert qualified is not None
    assert qualified["unit"] == "W/s"


def test_parse_value_does_not_treat_plain_unit_as_per_phrase():
    """`200 W` 这种没有 per 的写法不能被误当成 per 结构。"""
    parsed = extraction._parse_value("laser power of 200 W")
    assert parsed is not None
    assert parsed["unit"] == "W"
    assert parsed["matched"] == "200 W"


def test_parse_value_unchanged_for_symbol_units():
    """符号写法的既有行为不能被新增的 per 规则改变。"""
    cases = {
        "energy density of 55 J/mm3": "J/mm3",
        "oxygen below 500 ppm": "ppm",
        "laser power 200-400 W": "W",
    }
    for text, expected_unit in cases.items():
        parsed = extraction._parse_value(text)
        assert parsed is not None, text
        assert parsed["unit"] == expected_unit, text


def test_extract_scan_speed_from_per_phrase():
    """端到端：`1200 mm per second` 应被识别为扫描速度 1200 mm/s。"""
    hits = {hit.canonical: hit for hit in extraction.extract_parameters("The scan speed was 1200 mm per second.")}
    assert hits["扫描速度"].value_min == pytest.approx(1200.0)
    assert hits["扫描速度"].unit == "mm/s"


# --- 「volumetric」别名缺失（B05 数据前提） ---
# 英文摘要里体能量密度的标准写法是 volumetric energy density，
# 本体原先只收 volume energy density，导致绝大多数真实语料抽不到。


@pytest.mark.parametrize(
    "text",
    [
        "A volumetric energy density of 55 J per cubic millimetre was used.",
        "Volumetric energy density reached 70 J/mm3.",
        "The volumetric-energy-density was 60 J/mm3.",
        "volume energy density of 55 J/mm3",
    ],
)
def test_extract_volumetric_energy_density_alias_forms(text):
    """四种常见写法都要能被识别为体能量密度。"""
    hits = {hit.canonical: hit for hit in extraction.extract_parameters(text)}
    assert "体能量密度" in hits
    assert hits["体能量密度"].unit == "J/mm^3"


def test_volumetric_energy_density_end_to_end_with_per_phrase():
    """两个缺陷叠加的完整场景：volumetric 别名 + per 短语解析。"""
    hits = {hit.canonical: hit for hit in extraction.extract_parameters(
        "A volumetric energy density of 55 J per cubic millimetre was applied at a laser power of 200 W."
    )}
    assert hits["体能量密度"].value_min == pytest.approx(55.0)
    assert hits["激光功率"].value_min == pytest.approx(200.0)
