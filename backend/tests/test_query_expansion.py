"""跨语言 / 同义查询扩展用例。

覆盖点：
- 词表路径：中文术语 → 英文检索词（复用领域受控词表 + 补充表），最长优先匹配，值域不含中文；
- 大模型路径：词表未命中时由模型改写为英文关键词；模型不可用 → 如实降级（mode=none）；
- 英文查询不触发扩展（不引入噪声）；
- **关键回归**：中文查询在英文语料上从「0 命中」变为「能命中」；
- 命中充足时不做扩展；扩展不越权（可见性仍生效）。
"""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.services import chunking, query_expansion, rag


@pytest.fixture
def enable_llm(monkeypatch):
    """让 settings 认为大模型已配置（配合桩 chat_json 使用）。

    端点用「本机未监听端口」而非假域名：未加桩的调用会瞬时连接被拒，不会 DNS 超时。
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://127.0.0.1:9/v1", raising=False)
    monkeypatch.setattr(settings, "LLM_MODEL", "stub-expansion", raising=False)
    return settings


def _stub_llm(monkeypatch, payload: dict) -> list[dict]:
    calls: list[dict] = []

    def fake_chat_json(*, system, user, client=None, temperature=0.2, max_tokens=3000, **kwargs):
        calls.append({"system": system, "user": user})
        return payload, "stub-expansion"

    monkeypatch.setattr("app.services.llm.chat_json", fake_chat_json)
    return calls


# ---------------- 词表路径 ----------------


def test_bilingual_index_is_consistent() -> None:
    """词表值必须是「非空、且不含中文」的英文表述（防止词表写错导致检索词无效）。"""
    index = query_expansion.bilingual_index()

    assert index, "双语词表不应为空"
    for zh_term, english in index.items():
        assert query_expansion.has_cjk(zh_term), f"键必须是中文表述：{zh_term}"
        assert english, f"{zh_term} 缺少英文表述"
        for item in english:
            assert item.strip(), f"{zh_term} 存在空白英文表述"
            assert not query_expansion.has_cjk(item), f"{zh_term} 的英文表述仍含中文：{item}"


def test_expand_query_uses_ontology_dictionary() -> None:
    """中文查询按词表映射为英文检索词，最长优先（致密度 不被 密度 抢占）。"""
    expansion = query_expansion.expand_query("扫描速度对致密度的影响", allow_llm=False)

    assert expansion.mode == "ontology"
    assert expansion.used
    joined = " ".join(expansion.added_terms).lower()
    assert "scan speed" in joined or "scanning speed" in joined
    assert "relative density" in joined or "densification" in joined
    assert "扫描速度" in expansion.matched_terms
    assert "致密度" in expansion.matched_terms
    assert "密度" not in expansion.matched_terms, "最长优先原则下不应再匹配到更短的「密度」"
    assert expansion.expanded_query.startswith("扫描速度对致密度的影响")


def test_expand_query_english_query_needs_no_expansion() -> None:
    """纯英文查询不需要跨语言扩展。"""
    expansion = query_expansion.expand_query("laser powder bed fusion porosity", allow_llm=False)

    assert expansion.mode == "none"
    assert expansion.added_terms == []
    assert not expansion.used


def test_expand_query_is_cached_and_bounded() -> None:
    """词表进程内缓存；扩展词数量有上限（避免同义词过多稀释区分度）。"""
    assert query_expansion.bilingual_index() is query_expansion.bilingual_index()

    expansion = query_expansion.expand_query(
        "激光功率 扫描速度 层厚 孔隙率 缺陷 熔池 微观组织 力学性能 残余应力 优化 机理", allow_llm=False
    )
    assert len(expansion.added_terms) <= query_expansion.MAX_ADDED_TERMS


# ---------------- 大模型路径与降级 ----------------


def test_expand_query_uses_llm_when_dictionary_misses(monkeypatch, enable_llm) -> None:
    """词表未命中时由大模型改写为英文关键词，并如实标注 mode=llm。"""
    calls = _stub_llm(monkeypatch, {"keywords": "novel expression method, semantic fidelity"})

    expansion = query_expansion.expand_query("这套新奇说法到底站不站得住脚")

    assert calls, "词表未命中时应调用大模型"
    assert expansion.mode == "llm"
    assert expansion.added_terms == ["novel expression method", "semantic fidelity"]


def test_expand_query_degrades_honestly_without_model(monkeypatch) -> None:
    """未配置大模型且词表未命中时如实降级（mode=none + 说明），不编造检索词。"""
    expansion = query_expansion.expand_query("这套新奇说法到底站不站得住脚")

    assert expansion.mode == "none"
    assert expansion.added_terms == []
    assert "大模型" in expansion.note


# ---------------- 检索集成（关键回归） ----------------


def test_chinese_query_finds_english_documents(db, make_user, make_document) -> None:
    """关键回归：中文查询在英文语料上原本 0 命中，扩展后可命中（词表路径，无需模型）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(
        owner=user,
        title="Scan speed and relative density in laser powder bed fusion",
        abstract=(
            "Increasing scan speed reduces relative density and promotes balling defects "
            "in laser powder bed fusion of Ti-6Al-4V."
        ),
    )
    chunking.build_chunks(db, document)

    before = rag.search_chunks(db, user=user, query="扫描速度对致密度的影响", limit=8)
    assert before == [], "中文查询在英文语料上本应为 0 命中（问题基线）"

    hits, expansion = query_expansion.search_with_expansion(
        db, user=user, query="扫描速度对致密度的影响", limit=8
    )

    assert expansion is not None and expansion.mode == "ontology"
    assert hits, "扩展后应命中英文文献"
    assert hits[0].document.id == document.id
    assert hits[0].chunk.char_start >= 0 and hits[0].chunk.char_end > hits[0].chunk.char_start


def test_expansion_skipped_when_hits_are_sufficient(db, make_user, make_document) -> None:
    """英文查询命中充足时不触发扩展（不引入额外噪声与开销）。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(
        owner=user,
        title="Porosity in laser powder bed fusion",
        abstract="Porosity formation in laser powder bed fusion of alloys.",
    )
    chunking.build_chunks(db, document)

    hits, expansion = query_expansion.search_with_expansion(
        db, user=user, query="laser powder bed fusion porosity", limit=1
    )

    assert hits
    assert expansion is None, "命中数已达 limit 时不应再做扩展"


def test_expansion_respects_visibility(db, make_user, make_document) -> None:
    """扩展检索同样受可见性约束：他人私有英文文献不得因扩展而被读到。"""
    owner = make_user(email="exp-owner@imut.edu.cn")
    intruder = make_user(email="exp-other@imut.edu.cn")
    private = make_document(
        owner=owner,
        visibility="private",
        title="Scan speed effects on relative density",
        abstract="Scan speed reduces relative density in laser powder bed fusion.",
    )
    chunking.build_chunks(db, private)

    hits, _expansion = query_expansion.search_with_expansion(
        db, user=intruder, query="扫描速度对致密度的影响", limit=8
    )

    assert hits == [], "他人私有文献不可被检索到（扩展路径同样受限）"


def test_expansion_records_note_when_dictionary_misses(db, make_user, make_document) -> None:
    """中文查询但词表未命中且无模型时：仍返回原查询结果，并带上如实说明。"""
    user = make_user(email="member@imut.edu.cn")
    document = make_document(owner=user, title="Some study", abstract="Some abstract content.")
    chunking.build_chunks(db, document)

    hits, expansion = query_expansion.search_with_expansion(
        db, user=user, query="这套新奇说法到底站不站得住脚", limit=8
    )

    assert hits == []
    assert expansion is not None
    assert expansion.mode == "none"
    assert expansion.note
