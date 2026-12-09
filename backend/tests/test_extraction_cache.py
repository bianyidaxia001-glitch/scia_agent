"""抽取结果缓存与「不重抽」（B9-6）。

## 这一组用例守的是什么

B9-6 解决的是**不可复现**问题：LLM 在关系层面三次跑出 4/4/7 条（温度 0 压不住）。
图谱要当证据用，所以定了硬规则「同一文献 + 同一本体版本不重抽」。

三条必须锁住的行为：

1. **第二次建图一次模型都不调** —— 不是"调了但结果碰巧一样"
2. **重建出来的图与第一次完全相同**（按实体名/关系三元组比，不按 UUID）
3. **版本一变就重抽** —— 否则改了提示词却还是旧结果，比不做缓存更糟

## 一个容易写错的比对方式（第一版就栽在这）

`build_graph` 是整体重建，实体行 UUID 每次都变。用 `subject_id` 比对会
误报「结果不一致」—— 那是验证脚本的 bug，不是系统的。所以一律按**名字**比。

## 为什么还要测 source 标注

`_write_llm_result` 调 `builder.relate()` 时若不显式传 `source`，
会落到默认值 `lexicon` —— 模型抽的边被标成「词典确定的」，
比不标来源更危险（用户会信）。
"""

from __future__ import annotations

import pytest

from app.models.domain import SOURCE_LEXICON, SOURCE_LLM, SOURCE_MERGED, GraphEntity, GraphRelation
from app.services.domain import extraction_cache, graph as graph_service
from app.services.domain import llm_extraction

#: 一段足够长的医学摘要，保证 chunking 至少产出 1 块
ABSTRACT = (
    "纳入 2020 年 1 月至 2023 年 6 月收治的 214 例非小细胞肺癌患者，随机分为观察组与对照组。"
    "观察组给予信迪利单抗联合化疗，对照组单用化疗。主要终点为无进展生存期，"
    "次要终点为客观缓解率与不良反应发生率。结果显示观察组的无进展生存期显著长于对照组。"
)

#: 桩返回：3 实体 1 关系。**故意带 quote**，否则会被 quote 校验丢光。
#: 实体类型与谓词必须满足 `generic_ontology` 的类型约束，
#: 否则会被 `parse_extraction` 丢掉 —— 那样测的就不是缓存而是清洗逻辑了。
STUB_PAYLOAD = {
    "entities": [
        {"name": "非小细胞肺癌患者", "type": "research_object", "quote": "非小细胞肺癌患者"},
        {"name": "信迪利单抗联合化疗", "type": "method", "quote": "信迪利单抗联合化疗"},
        {"name": "无进展生存期", "type": "metric", "quote": "无进展生存期"},
        {"name": "客观缓解率", "type": "metric", "quote": "客观缓解率"},
    ],
    "relations": [
        {
            "subject": "信迪利单抗联合化疗",
            "predicate": "measures",
            "object": "无进展生存期",
            "quote": "主要终点为无进展生存期",
            "confidence": 0.9,
        }
    ],
}


@pytest.fixture
def llm_counter(monkeypatch):
    """桩 + 调用计数器。返回计数器，测完断言它涨没涨。

    **每次返回不同的关系**，模拟真实的不可复现性（实测 deepseek 三次跑出 4/4/7 条）。
    用固定返回值的桩测不出问题：那样即使缓存失效，重建结果也一样，
    「三次一致」会假通过 —— 第一版就是这么写的，负向验证时漏掉了
    `test_rebuild_produces_identical_graph`。
    """
    calls = {"n": 0}

    def _stub(**kwargs):
        calls["n"] += 1
        payload = {
            "entities": list(STUB_PAYLOAD["entities"]),
            "relations": list(STUB_PAYLOAD["relations"]),
        }
        # 第 2 次起多给一条关系（合法类型对：method --measures--> metric）。
        # 这样「缓存失效」会让重建结果真的变化，而不是碰巧相同。
        if calls["n"] >= 2:
            payload["relations"].append(
                {
                    "subject": "信迪利单抗联合化疗",
                    "predicate": "measures",
                    "object": "客观缓解率",
                    "quote": "次要终点为客观缓解率",
                    "confidence": 0.7,
                }
            )
        return payload, "stub-model"

    monkeypatch.setattr(llm_extraction.llm, "chat_json", _stub)
    return calls


@pytest.fixture
def medical_doc(db, make_user):
    """一篇第三学科文献（标签里没有「材料科学」/「金融经济」）。"""
    from app.services import chunking

    user = make_user(email="b9-cache@imut.edu.cn")
    doc = _make_doc(db, user, "临床医学")
    db.commit()
    chunking.build_chunks(db, doc)
    db.commit()
    return doc, user


def _make_doc(db, user, tag: str):
    import uuid as uuid_module

    from app.models.document import Document
    from app.services.metadata.dedup import tags_to_text, title_key

    title = f"缓存测试文献（{tag}）"
    doc = Document(
        title=title,
        authors=[],
        year=2024,
        venue="测试",
        abstract=ABSTRACT,
        keywords=[],
        source_type="manual",
        metadata_confidence=1.0,
        dedup_key=f"b9c:{uuid_module.uuid4()}",
        title_key=title_key(title),
        tags=[tag],
        tags_text=tags_to_text([tag]),
        owner_id=user.id,
    )
    db.add(doc)
    db.flush()
    return doc


def _snapshot(db):
    """按名字快照（不按 UUID —— 见模块 docstring）。"""
    by_id = {e.id: e.display_name for e in db.query(GraphEntity).all()}
    ents = sorted((e.entity_type, e.display_name) for e in db.query(GraphEntity).all())
    rels = sorted(
        (by_id.get(r.subject_id, "?"), r.predicate, by_id.get(r.object_id, "?"))
        for r in db.query(GraphRelation).all()
    )
    return ents, rels


# ---------------------------------------------------------------- 缓存生效

def test_second_build_makes_zero_model_calls(db, medical_doc, llm_counter) -> None:
    """核心用例：第二次建图**一次模型都不调**。

    用计数器而不是「结果相同」来判 —— 结果相同可能只是碰巧。
    """
    doc, user = medical_doc

    llm_counter["n"] = 0
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    first_calls = llm_counter["n"]
    assert first_calls > 0, "第一次就该调模型"

    llm_counter["n"] = 0
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    assert llm_counter["n"] == 0, "第二次不该调模型（缓存未生效）"


def test_rebuild_produces_identical_graph(db, medical_doc, llm_counter) -> None:
    """重建出来的图与第一次完全相同 —— 这是「不重抽」要换来的东西。"""
    doc, user = medical_doc

    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    first = _snapshot(db)
    assert first[0], "第一次就该有实体"

    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    assert _snapshot(db) == first


def test_three_rebuilds_are_stable(db, medical_doc, llm_counter) -> None:
    """连跑三次都一致 —— 实测 LLM 原生的关系数是 4/4/7，这里必须是 7/7/7。"""
    doc, user = medical_doc
    snaps = []
    for _ in range(3):
        graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
        snaps.append(_snapshot(db))
    assert snaps[0] == snaps[1] == snaps[2]
    assert llm_counter["n"] == 1, f"三次只该调一次模型，实际 {llm_counter['n']}"


def test_cache_row_written_once(db, medical_doc, llm_counter) -> None:
    """同一 (文献, 本体) 只留一行缓存，重建不新增。"""
    doc, user = medical_doc
    for _ in range(3):
        graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    rows = db.query(extraction_cache.DomainExtraction).all()
    assert len(rows) == 1
    assert rows[0].document_id == doc.id
    assert rows[0].ontology_id == "generic"
    assert rows[0].entity_count > 0


# ---------------------------------------------------------------- 版本失效

def test_version_change_triggers_reextract(db, medical_doc, llm_counter, monkeypatch) -> None:
    """改了抽取器版本必须重抽。

    否则「改了提示词但图没变」—— 用户以为改生效了，实际还在用旧结果，
    比不做缓存更难察觉。
    """
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")

    monkeypatch.setattr(llm_extraction, "EXTRACTOR_REVISION", "999")
    llm_counter["n"] = 0
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    assert llm_counter["n"] > 0, "版本变了却没重抽"


def test_version_string_includes_prompt_and_code() -> None:
    """版本串必须同时含提示词版本与代码版本。

    只含一个的话，改了另一个不会失效 —— 而那种漏改极难发现。
    """
    v = llm_extraction.ontology_version()
    assert llm_extraction.prompt_version() in v
    assert f"code{llm_extraction.EXTRACTOR_REVISION}" in v


# ---------------------------------------------------------------- 来源标注

def test_llm_entities_are_marked_llm(db, medical_doc, llm_counter) -> None:
    """模型抽的实体必须标 `llm`，不能落成默认的 `lexicon`。"""
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    sources = {e.source for e in db.query(GraphEntity).all()}
    assert sources == {SOURCE_LLM}, f"实体来源不对：{sources}"


def test_llm_relations_are_marked_llm(db, medical_doc, llm_counter) -> None:
    """模型抽的关系必须标 `llm`。

    这里曾经有 bug：`_write_llm_result` 调 `relate()` 时漏传 `source`，
    落到默认值 `lexicon` —— 模型给的边顶着"词典确定"的标签，比不标更危险。
    """
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    sources = {r.source for r in db.query(GraphRelation).all()}
    assert sources == {SOURCE_LLM}, f"关系来源不对：{sources}"


def test_source_defaults_to_lexicon_for_old_paths(db, make_user, make_document) -> None:
    """词典路径不传 source 时默认 lexicon —— 历史调用点一行不改。"""
    user = make_user(email="b9-lex@imut.edu.cn")
    doc = make_document(owner=user, tags=["材料科学"], paragraphs=4)
    db.commit()
    graph_service.build_graph(db, actor=user, documents=[doc])
    sources = {e.source for e in db.query(GraphEntity).all()}
    assert sources <= {SOURCE_LEXICON, SOURCE_MERGED}
    assert SOURCE_LLM not in sources


# ---------------------------------------------------------------- 缓存工具

def test_get_cached_returns_none_on_version_mismatch(db, medical_doc, llm_counter) -> None:
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")

    hit = extraction_cache.get_cached(
        db, document_id=doc.id, ontology_id="generic",
        version=llm_extraction.ontology_version(),
    )
    assert hit is not None
    assert hit.entities

    miss = extraction_cache.get_cached(
        db, document_id=doc.id, ontology_id="generic", version="别的版本"
    )
    assert miss is None, "版本不符必须返回 None"


def test_purge_scoped_by_document(db, make_user, llm_counter) -> None:
    """`purge(document_id=...)` 只清那一篇，不误删别的。"""
    user = make_user(email="b9-purge@imut.edu.cn")
    a = _make_doc(db, user, "临床医学")
    b = _make_doc(db, user, "教育学")
    db.commit()
    from app.services import chunking

    for doc in (a, b):
        chunking.build_chunks(db, doc)
        db.commit()
        graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")

    assert len(db.query(extraction_cache.DomainExtraction).all()) == 2
    n = extraction_cache.purge(db, document_id=a.id)
    assert n == 1
    left = db.query(extraction_cache.DomainExtraction).all()
    assert len(left) == 1 and left[0].document_id == b.id


def test_cache_stats_aggregates(db, medical_doc, llm_counter) -> None:
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")
    stats = extraction_cache.cache_stats(db)
    assert stats["documents_cached"] == 1
    assert stats["by_ontology"].get("generic") == 1
    assert stats["total_entities"] > 0


# ---------------------------------------------------------------- B9-8 构建报告

def test_build_reports_sources_and_ontologies(db, medical_doc, llm_counter) -> None:
    """构建报告要能看出「多少来自词典、多少来自模型、用了哪几套本体」。

    这是 B9-8 的核心：没有这两个分布，「加了 LLM 抽取到底有没有效果」
    只能翻日志；「第三学科有没有真的进 generic」也看不出来。
    """
    doc, user = medical_doc
    stats = graph_service.build_graph(
        db, actor=user, documents=[doc], ontology_id="generic"
    )

    assert stats["sources"].get("llm", 0) > 0, f"没统计到 llm：{stats['sources']}"
    assert stats["ontologies"] == {"generic": 1}, stats["ontologies"]


def test_build_persists_distributions_to_record(db, medical_doc, llm_counter) -> None:
    """分布要落库，不能只放在返回值里 —— 否则历史构建查不到。"""
    from app.models.domain import GraphBuild

    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")

    build = db.query(GraphBuild).order_by(GraphBuild.created_at.desc()).first()
    assert build is not None
    assert build.sources and build.sources.get("llm", 0) > 0
    assert build.ontologies == {"generic": 1}


def test_graph_stats_exposes_sources_now(db, medical_doc, llm_counter) -> None:
    """`graph_stats` 要给出当前来源分布，前端图谱页读的是这里。"""
    doc, user = medical_doc
    graph_service.build_graph(db, actor=user, documents=[doc], ontology_id="generic")

    stats = graph_service.graph_stats(db)
    assert stats["sources_now"].get("llm", 0) > 0
    assert stats["last_build"]["sources"].get("llm", 0) > 0
    assert stats["last_build"]["ontologies"] == {"generic": 1}


def test_lexicon_only_build_has_no_llm_source(db, make_user, make_document) -> None:
    """纯词典路径不该出现 llm —— 否则前端提示会误报「有模型参与」。"""
    user = make_user(email="b9-pure@imut.edu.cn")
    doc = make_document(owner=user, tags=["材料科学"], paragraphs=4)
    db.commit()
    stats = graph_service.build_graph(db, actor=user, documents=[doc])
    assert "llm" not in stats["sources"]
    assert stats["ontologies"].get("additive") == 1
