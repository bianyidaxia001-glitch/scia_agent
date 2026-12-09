"""图谱年份索引与时间轴（B7-5）。

## 这组用例守的三件事

1. **年份只能来自 `evidence` 里能对上的文献**。对不上就是 `None`，
   **不许猜**（塞进「最早那一年」会让早期凭空多出一批边）。
2. **一条关系跨多年证据时取最早**。取最晚的话，一个 2015 年就提出的机制
   会显示成 2024 年才出现 —— 时间轴的意义正好反过来。
3. **UUID 两种写法都要认**。`evidence` 里是带连字符的 36 位，
   `sa.Uuid` 在 SQLite 存 32 位无连字符 hex；不统一就一条都匹配不上，
   而且**不报错、返回空** —— 第一版就是这么算出「0/439」的。
"""

from __future__ import annotations

import uuid

from app.models.domain import GraphEntity, GraphRelation
from app.services.domain import graph_view as graph


def _entity(db, name: str, *, entity_type: str = "material"):
    item = GraphEntity(
        entity_type=entity_type,
        canonical_name=name,
        normalized_name=name.lower(),
        display_name=name,
        attributes={},
        mention_count=2,
        document_count=1,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _relation(db, subject, obj, evidence: list[dict] | None = None, predicate: str = "influences"):
    row = GraphRelation(
        subject_id=subject.id,
        object_id=obj.id,
        predicate=predicate,
        polarity=1,
        support_count=len(evidence or []) or 1,
        confidence=0.8,
        evidence=evidence or [],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _evidence(document) -> dict:
    """一条 evidence 项，`document_id` 用**带连字符**的写法（真实数据就是这样）。"""
    return {
        "document_id": str(document.id),
        "document_title": document.title,
        "chunk_id": str(uuid.uuid4()),
        "snippet": "laser power",
    }


# ---------------------------------------------------------------------------
# 一、年份归集
# ---------------------------------------------------------------------------


def test_relation_year_comes_from_evidence_document(db, make_user, make_document):
    """关系的年份 = 证据文献里最早的那一年。"""
    doc = make_document(owner=make_user(), year=2019)
    a = _entity(db, "激光功率")
    b = _entity(db, "致密度", entity_type="property")
    rel = _relation(db, a, b, [_evidence(doc)])

    years = graph.first_year_by_relation(db, [rel.id])
    assert years[str(rel.id)] == 2019


def test_multi_year_evidence_takes_earliest(db, make_user, make_document):
    """一条关系有多篇证据（2015 / 2024）时取 **2015**。

    取最晚会让「早就提出的机制」显示成今年才出现 —— 时间轴的方向就反了。
    """
    owner = make_user()
    old = make_document(owner=owner, title="早期工作", year=2015)
    new = make_document(owner=owner, title="近期工作", year=2024)
    a = _entity(db, "扫描速度")
    b = _entity(db, "孔隙", entity_type="defect")
    rel = _relation(db, a, b, [_evidence(new), _evidence(old)])

    years = graph.first_year_by_relation(db, [rel.id])
    assert years[str(rel.id)] == 2015


def test_relation_without_evidence_has_no_year(db, make_user):
    """没有 evidence 的关系**没有年份**，不能编一个。"""
    a = _entity(db, "气氛")
    b = _entity(db, "氧化", entity_type="defect")
    rel = _relation(db, a, b, [])

    assert graph.first_year_by_relation(db, [rel.id]) == {}


def test_evidence_pointing_to_missing_document_is_ignored(db, make_user, make_document):
    """evidence 里的 document_id 查不到（文献被删）时跳过，不抛异常。"""
    doc = make_document(owner=make_user(), year=2020)
    a = _entity(db, "脉冲频率")
    b = _entity(db, "裂纹", entity_type="defect")
    ghost = dict(_evidence(doc))
    ghost["document_id"] = str(uuid.uuid4())  # 指向不存在的文献
    rel = _relation(db, a, b, [ghost, _evidence(doc)])

    assert graph.first_year_by_relation(db, [rel.id]) == {str(rel.id): 2020}


def test_broken_evidence_json_does_not_break_the_graph(db, make_user):
    """`evidence` 是脏 JSON 时当空处理 —— 一条脏数据不该让整张图打不开。"""
    a = _entity(db, "粉末材料")
    b = _entity(db, "未熔合", entity_type="defect")
    rel = _relation(db, a, b, [])
    # 直接写坏字段，绕开构造函数的类型标注
    rel.evidence = "{not json"
    db.commit()

    assert graph.first_year_by_relation(db, [rel.id]) == {}


def test_document_year_none_is_skipped(db, make_user, make_document):
    """文献没有年份（`year=NULL`）时不计入，不按 0 处理。"""
    doc = make_document(owner=make_user(), year=2024)
    doc.year = None
    db.commit()

    a = _entity(db, "热输入")
    b = _entity(db, "变形", entity_type="defect")
    rel = _relation(db, a, b, [_evidence(doc)])

    assert graph.first_year_by_relation(db, [rel.id]) == {}


# ---------------------------------------------------------------------------
# 二、年份分布（滑块刻度）
# ---------------------------------------------------------------------------


def test_year_index_buckets_are_sorted_and_bounded(db, make_user, make_document):
    """桶按年份升序，上下界等于最小/最大桶。"""
    owner = make_user()
    d2008 = make_document(owner=owner, title="A", year=2008)
    d2021 = make_document(owner=owner, title="B", year=2021)

    hub = _entity(db, "激光熔覆")
    x = _entity(db, "气孔", entity_type="defect")
    y = _entity(db, "开裂", entity_type="defect")
    _relation(db, hub, x, [_evidence(d2008)])
    _relation(db, hub, y, [_evidence(d2021)])

    index = graph.year_index(db)

    years = [bucket["year"] for bucket in index["buckets"]]
    assert years == sorted(years) == [2008, 2021]
    assert index["year_from"] == 2008
    assert index["year_to"] == 2021
    assert index["relations_with_year"] == 2


def test_year_index_counts_relations_not_evidence(db, make_user, make_document):
    """同一年里两篇文献支撑同一条关系，只算 **1 条关系**。

    ## 为什么这条重要

    按 evidence 计数会让「证据多的关系」在直方图上被放大数倍，
    用户看到的曲线反映的是「有人反复引用」而不是「那一年出现了多少关系」。
    """
    owner = make_user()
    d1 = make_document(owner=owner, title="A", year=2018)
    d2 = make_document(owner=owner, title="B", year=2018)

    a = _entity(db, "层间温度")
    b = _entity(db, "残余应力", entity_type="property")
    _relation(db, a, b, [_evidence(d1), _evidence(d2)])

    index = graph.year_index(db)
    assert index["relations_with_year"] == 1
    assert index["buckets"] == [{"year": 2018, "relations": 1}]


def test_year_index_reports_relations_without_year(db, make_user):
    """没有年份的关系如实计数，不进任何桶。"""
    a = _entity(db, "保护气体")
    b = _entity(db, "氮化", entity_type="defect")
    _relation(db, a, b, [])

    index = graph.year_index(db)
    assert index["buckets"] == []
    assert index["relations_with_year"] == 0
    assert index["relations_without_year"] == 1
    assert index["year_from"] is None
    assert index["year_to"] is None


def test_year_index_filters_by_ontology(db, make_user, make_document):
    """按本体筛时，桶里只剩该本体的关系。

    演示库里金融与材料是两套实体类型，混在一起会让材料那条曲线的形状
    被金融的导入批次带偏。
    """
    owner = make_user()
    doc = make_document(owner=owner, year=2019)

    m1 = _entity(db, "激光功率", entity_type="material")
    m2 = _entity(db, "致密度", entity_type="property")
    f1 = _entity(db, "绿色金融", entity_type="policy")
    f2 = _entity(db, "企业创新", entity_type="outcome")
    _relation(db, m1, m2, [_evidence(doc)])
    _relation(db, f1, f2, [_evidence(doc)])

    material = graph.year_index(db, ontology="additive")
    finance = graph.year_index(db, ontology="corporate_finance")
    both = graph.year_index(db)

    assert material["relations_with_year"] == 1
    assert finance["relations_with_year"] == 1
    assert both["relations_with_year"] == 2


def test_cross_ontology_relation_is_excluded_from_both(db, make_user, make_document):
    """两端分属不同本体的关系，**两边都不算**。

    这是刻意的：它既不是材料研究也不是金融研究，硬塞进某一边
    会让那一边的时间轴多出一条不属于它的边。
    """
    owner = make_user()
    doc = make_document(owner=owner, year=2020)

    m = _entity(db, "激光功率", entity_type="material")
    f = _entity(db, "融资约束", entity_type="outcome")
    _relation(db, m, f, [_evidence(doc)])

    assert graph.year_index(db, ontology="additive")["relations_with_year"] == 0
    assert graph.year_index(db, ontology="corporate_finance")["relations_with_year"] == 0
    # 不筛本体时它是存在的 —— 说明上面的 0 是筛掉的，不是没算出来
    assert graph.year_index(db)["relations_with_year"] == 1


# ---------------------------------------------------------------------------
# 三、子图带上年份
# ---------------------------------------------------------------------------


def test_subgraph_nodes_and_edges_carry_first_year(db, make_user, make_document):
    """子图的节点与边都带 `first_year`，前端才能本地筛。"""
    owner = make_user()
    doc = make_document(owner=owner, year=2017)

    a = _entity(db, "激光功率")
    b = _entity(db, "孔隙率", entity_type="property")
    _relation(db, a, b, [_evidence(doc)])

    result = graph.subgraph(db)
    assert result["edges"], "应有边"
    assert result["edges"][0]["first_year"] == 2017
    assert all(node["first_year"] == 2017 for node in result["nodes"])


def test_node_takes_earliest_of_its_edges(db, make_user, make_document):
    """节点取**所连边里最早**的年份，不是最后一条边的。"""
    owner = make_user()
    old = make_document(owner=owner, title="2013", year=2013)
    new = make_document(owner=owner, title="2022", year=2022)

    hub = _entity(db, "熔池")
    a = _entity(db, "匙孔", entity_type="defect")
    b = _entity(db, "飞溅", entity_type="defect")
    _relation(db, hub, a, [_evidence(old)])
    _relation(db, hub, b, [_evidence(new)])

    result = graph.subgraph(db)
    by_name = {node["name"]: node for node in result["nodes"]}
    assert by_name["熔池"]["first_year"] == 2013
    assert by_name["匙孔"]["first_year"] == 2013
    assert by_name["飞溅"]["first_year"] == 2022


def test_center_mode_also_carries_year(db, make_user, make_document):
    """中心模式（点开某个实体）同样带年份 —— 两条路径不能只有一条有。"""
    owner = make_user()
    doc = make_document(owner=owner, year=2016)

    center = _entity(db, "扫描策略")
    other = _entity(db, "翘曲", entity_type="defect")
    _relation(db, center, other, [_evidence(doc)])

    result = graph.subgraph(db, center_id=center.id)
    assert result["center_id"] == str(center.id)
    assert all(node["first_year"] == 2016 for node in result["nodes"])


# ---------------------------------------------------------------------------
# 四、端点
# ---------------------------------------------------------------------------


def test_years_endpoint_requires_auth(client):
    """未登录不能读图谱年份分布（与其他图谱端点一致）。"""
    resp = client.get("/api/v1/domain/graph/years")
    assert resp.status_code in (401, 403), resp.text


def test_years_endpoint_returns_buckets(client, db, make_user, make_document, bearer):
    """端点返回 buckets 与上下界，`ontology` 参数生效。"""
    owner = make_user()
    doc = make_document(owner=owner, year=2013)

    a = _entity(db, "送粉速率")
    b = _entity(db, "稀释率", entity_type="property")
    _relation = GraphRelation(
        subject_id=a.id,
        object_id=b.id,
        predicate="influences",
        polarity=1,
        support_count=1,
        confidence=0.8,
        evidence=[{"document_id": str(doc.id), "document_title": doc.title}],
    )
    db.add(_relation)
    db.commit()

    resp = client.get("/api/v1/domain/graph/years?ontology=material", headers=bearer(owner))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["year_from"] == 2013
    assert body["year_to"] == 2013
    assert body["buckets"] == [{"year": 2013, "relations": 1}]
    assert body["relations_with_year"] == 1


def test_subgraph_endpoint_returns_first_year(client, db, make_user, make_document, bearer):
    """子图端点把 `first_year` 带到前端。"""
    owner = make_user()
    doc = make_document(owner=owner, year=2012)

    a = _entity(db, "激光脉宽")
    b = _entity(db, "热影响区", entity_type="defect")
    db.add(
        GraphRelation(
            subject_id=a.id,
            object_id=b.id,
            predicate="influences",
            polarity=1,
            support_count=1,
            confidence=0.8,
            evidence=[{"document_id": str(doc.id), "document_title": doc.title}],
        )
    )
    db.commit()

    resp = client.get("/api/v1/domain/graph/subgraph?max_nodes=20", headers=bearer(owner))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["edges"], "应有边"
    assert body["edges"][0]["first_year"] == 2012
    assert all(node["first_year"] == 2012 for node in body["nodes"])


def test_subgraph_year_filter_applies_before_top_n(db, make_user, make_document):
    """年份区间在**取 top-N 之前**生效（B7-5 的关键）。

    ## 为什么这条最重要

    按度数取 top-120 再在结果里按年份筛，会让早期年份永远空白：
    2004 年的关系度数天然低，进不了 top-120，滑块滑过去一个节点都没有。
    这条用例造一个「近年高热度 + 早期低热度」的形状，断言早期区间能取到东西。
    """
    owner = make_user()
    old_doc = make_document(owner=owner, title="2005 老工作", year=2005)
    new_docs = [make_document(owner=owner, title=f"2024-{i}", year=2024) for i in range(3)]

    # 早期：一条边，两端度数各 1
    a = _entity(db, "早期方法")
    b = _entity(db, "早期结论", entity_type="property")
    _relation(db, a, b, [_evidence(old_doc)])

    # 近年：**两个** hub 各连同一批 leaf → leaf 度数 = 2，hub 度数 = 5。
    #
    # ## 为什么不用「一个 hub 连 8 个 leaf」
    #
    # 那样 11 个节点度数全是 1，top-5 的截断落在**并列**上，而并列时的顺序是
    # `str(uuid)` —— 随机的。单独跑时早期节点没进 top-5、全量跑时进了，
    # 于是这条用例变成 flaky（实测就是这么挂的）。
    #
    # 让近年节点度数严格 ≥ 2、早期节点 = 1，截断就不依赖排序了。
    hub_a = _entity(db, "热门实体A")
    hub_b = _entity(db, "热门实体B")
    for index in range(5):
        leaf = _entity(db, f"热点{index}", entity_type="defect")
        _relation(db, hub_a, leaf, [_evidence(new_docs[index % 3])])
        _relation(db, hub_b, leaf, [_evidence(new_docs[index % 3])])

    # 只给 5 个名额：全量模式下 2 个 hub + 3 个 leaf 占满，早期那条边被挤出
    full = graph.subgraph(db, max_nodes=5)
    full_names = {node["name"] for node in full["nodes"]}
    assert "早期方法" not in full_names, "前置条件：全量 top-5 里不该有早期节点"

    # 限定 2005：早期那条边必须出现在结果里
    early = graph.subgraph(db, max_nodes=5, year_from=2005, year_to=2005)
    early_names = {node["name"] for node in early["nodes"]}
    assert "早期方法" in early_names, "限定年份后应能取到早期节点"
    assert all(edge["first_year"] == 2005 for edge in early["edges"])


def test_subgraph_year_filter_excludes_relations_without_year(db, make_user, make_document):
    """指定年份区间时，没有年份证据的边被排除。

    它们不属于任何一年，留下来会让「2005 年」里混进不知道哪年的边。
    """
    owner = make_user()
    doc = make_document(owner=owner, year=2020)

    a = _entity(db, "有年份的源")
    b = _entity(db, "有年份的靶", entity_type="property")
    _relation(db, a, b, [_evidence(doc)])

    x = _entity(db, "没年份的源")
    y = _entity(db, "没年份的靶", entity_type="property")
    _relation(db, x, y, [])

    filtered = graph.subgraph(db, max_nodes=50, year_from=2015, year_to=2025)
    names = {node["name"] for node in filtered["nodes"]}
    assert "有年份的源" in names
    assert "没年份的源" not in names


def test_subgraph_empty_year_range_returns_empty_not_full_graph(db, make_user, make_document):
    """区间内什么都没有时返回**空图**，不退回全图。

    退回全图会让用户以为滑块没生效 —— 拖到 2030 还看到满屏节点。
    """
    owner = make_user()
    doc = make_document(owner=owner, year=2019)
    a = _entity(db, "激光功率")
    b = _entity(db, "熔深", entity_type="property")
    _relation(db, a, b, [_evidence(doc)])

    result = graph.subgraph(db, max_nodes=50, year_from=2030, year_to=2035)
    assert result["nodes"] == []
    assert result["edges"] == []
    assert result["total_nodes"] == 0
