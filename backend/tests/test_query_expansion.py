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


# ======================================================================================
# 改写默认开启与超时约束（2026-11-27）
#
# 这三条锁的是"改了默认值之后不能悄悄退回去"：
# 默认值退回 false → 口语化查询查不到（有实测的失败案例）；
# 超时退回 90 秒 → 模型一挂，用户点搜索要卡一分半；
# 重试次数退回 2 → 超时叠加退避，等待时间翻倍。
# ======================================================================================


def test_search_request_defaults_to_deep_rewrite_on() -> None:
    """检索请求的 deep_rewrite 默认必须是 True。

    2026-11-27 从默认关闭改为默认开启，依据是实测：
    「打印件内部有空洞怎么办」不开改写时第 1 位是一篇金融文献，
    开了之后目标文献升到第 1（口语化集 MRR 0.667 → 0.733）。

    如果有人（包括未来的我）图省事把默认改回 False，这条会立刻拦住。
    """
    from app.schemas.rag import RagSearchRequest

    assert RagSearchRequest.model_fields["deep_rewrite"].default is True, (
        "deep_rewrite 默认值被改回 False 了。"
        "改之前先跑 _工作区/_eval_rag.py --set colloquial 看 MRR 会不会掉。"
    )


def test_expansion_uses_short_timeout_and_no_retry(monkeypatch) -> None:
    """改写必须用短超时且不重试。

    写成断言而不是注释，是因为这两个参数**看起来像可省的细节**：
    沿用默认的 90 秒超时 + 2 次重试，行为在单元测试里完全正常（mock 不走网络），
    只有真机上模型挂掉时才暴露 —— 那时用户要对着搜索框等三分多钟。

    所以这里直接检查传给 chat_json 的实参。
    """
    from app.services import llm as llm_module
    from app.services import prompts, query_expansion

    captured: dict[str, object] = {}

    def _fake_chat_json(**kwargs):
        captured.update(kwargs)
        return {"keywords": "porosity defect"}, "fake-model"

    monkeypatch.setattr(llm_module, "chat_json", _fake_chat_json)
    # expand_query 内部是 `from app.services.llm import chat_json`，
    # 所以补丁要打在 query_expansion 的命名空间上
    monkeypatch.setattr(query_expansion, "chat_json", _fake_chat_json, raising=False)

    expansion = query_expansion.expand_query("这个词表里没有的说法", allow_llm=True)

    assert expansion.mode == "llm"
    assert captured.get("timeout") == query_expansion.QUERY_EXPANSION_TIMEOUT_SECONDS
    assert captured.get("timeout", 0) <= 10, "改写超时超过 10 秒，用户会以为卡死"
    assert captured.get("max_attempts") == 1, "改写不该重试：失败有词表兜底，重试只会让用户多等"


def test_llm_failure_degrades_instead_of_failing(monkeypatch, db, make_user, make_document) -> None:
    """模型挂掉时必须降级成"按原查询检索"，不能把整次检索打挂。

    这是默认开启后最要紧的兜底：开默认值意味着**每个**未命中词表的查询
    都会碰模型，模型不可用从"少数情况"变成"必然会遇到"。
    """
    from app.services import llm as llm_module
    from app.services import query_expansion

    user = make_user(email="degrade@imut.edu.cn")
    document = make_document(
        owner=user, title="Porosity in laser powder bed fusion", abstract="porosity content"
    )
    chunking.build_chunks(db, document)

    def _boom(**_kwargs):
        raise llm_module.LLMError("模拟模型不可用", kind="network")

    monkeypatch.setattr(query_expansion, "chat_json", _boom, raising=False)

    hits, expansion = query_expansion.search_with_expansion(
        db, user=user, query="零件里面有气泡是怎么回事", limit=8, allow_llm=True
    )

    # 关键：不抛异常，返回 200（这里是正常返回）
    assert isinstance(hits, list)
    assert expansion is not None
    assert expansion.mode == "none"
    assert "不可用" in expansion.note


# ======================================================================================
# 口语化查询覆盖（R2，2026-12-18）
#
# 口语化评测集 10 → 30 条后重测：只靠原词表 recall@5 26.7%（8/30）。
# 补了「人话 → 论文写法」的口语映射 + 修正词表合并顺序后 96.7%（29/30），
# 真实集 87.1% 不降、合成集 99.7% 不动。这几条钉住的是最容易悄悄退回去的行为。
# ======================================================================================


def test_supplementary_terms_precede_ontology_aliases() -> None:
    """补充表的英文写法必须排在本体别名前面（2026-12-18 改）。

    `expand_query` 每个中文词只取前 `MAX_ENGLISH_PER_TERM`(2) 个英文写法。
    分析师的本体别名是 `analysts` / `financial analysts`（复数）——
    它们排前面时，真正出现在标题里的单数 `analyst`（Analyst Coverage）被截掉，
    口语化查询「券商分析师天天盯着上市公司有什么用」查不到 gold（排 None）。

    改回本体优先 → 这条立刻变红。
    """
    assert query_expansion.bilingual_index()["分析师"][:2] == ("analyst", "analysts")


def test_analyst_singular_reaches_expansion() -> None:
    """口语「券商分析师…」扩展后必须能拿到单数 analyst（不只是复数 analysts）。"""
    expansion = query_expansion.expand_query("券商分析师天天盯着上市公司有什么用", allow_llm=False)

    assert expansion.mode == "ontology"
    lowered = [item.lower() for item in expansion.added_terms]
    assert "analyst" in lowered


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("公司捐钱做慈善是真心的吗", "corporate social responsibility"),
        ("公司收入少了成本为什么降不下来", "cost stickiness"),
        ("给客户赊账卖货收不回钱怎么办", "trade credit"),
        ("用人工智能预测经济走势靠谱吗", "artificial intelligence"),
        ("公司内部管理乱七八糟是不是更容易出事", "internal control"),
        ("地方政府欠太多债会出什么大事", "public debt"),
        ("环保做得好的公司是不是更值钱", "esg"),
        ("什么样的公司更愿意搞研发", "innovation"),
        ("企业搞数字化到底有没有用", "digital transformation"),
    ],
)
def test_colloquial_phrases_expand_to_corpus_terms(query: str, expected: str) -> None:
    """口语说法要扩得出语料里真实存在的英文写法（确定性词表，不调模型）。

    英文侧不是直译：`慈善` 连的是 `corporate social responsibility`（标题写法），
    `降不下来` 连的是 `cost stickiness`，`赊账` 连的是 `trade credit`。
    """
    expansion = query_expansion.expand_query(query, allow_llm=False)

    assert expansion.mode == "ontology"
    assert expected in [item.lower() for item in expansion.added_terms]
