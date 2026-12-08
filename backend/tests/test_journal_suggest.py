"""候选期刊推荐（B5-33，2026-12-08）。

## 这个文件守什么

1. **排序可解释**：按「相近论文数」排，不搞黑箱加权；
2. **失败不编**：Crossref 不可达时明确 503，不返回猜的列表；
3. **免责必须在响应里**：「不含影响因子 / 分区 / 录用率」要跟列表一起给，
   因为用户看到 5 本刊第一反应就是「哪本好中」，而这份数据答不了。

## 为什么全部 mock

真调 Crossref 会让用例依赖网络与对方服务状态 —— 它慢、会变、会挂。
这里用 `httpx.MockTransport` 注入固定响应，测的是**排序与降级**，
不是「Crossref 今天有没有挂」。
"""
from __future__ import annotations

import json

import httpx
import pytest

from app.services import journal_suggest
from app.services.journal_suggest import MAX_CANDIDATES, SEARCH_ROWS


def _mock_client(items: list[dict]) -> httpx.Client:
    """构造一个返回固定结果的 httpx 客户端。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"message": {"items": items}},
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def _item(container: str | None, title: str = "Some paper", publisher: str = "Elsevier") -> dict:
    return {
        "container-title": [container] if container is not None else [],
        "title": [title],
        "publisher": publisher,
    }


# ---------------------------------------------------------------------------
# 一、排序
# ---------------------------------------------------------------------------


def test_rank_orders_by_match_count():
    """出现次数最多的刊排第一。"""
    items = [
        _item("Additive Manufacturing", "A"),
        _item("Additive Manufacturing", "B"),
        _item("Additive Manufacturing", "C"),
        _item("Materials & Design", "D"),
    ]
    candidates = journal_suggest.suggest(title="激光增材制造", client=_mock_client(items))

    assert candidates[0].name == "Additive Manufacturing"
    assert candidates[0].match_count == 3
    assert candidates[1].name == "Materials & Design"
    assert candidates[1].match_count == 1


def test_rank_caps_at_max_candidates():
    """最多 5 本。"""
    items = [_item(f"Journal {i}") for i in range(20)]
    candidates = journal_suggest.suggest(title="x", client=_mock_client(items))
    assert len(candidates) <= MAX_CANDIDATES


def test_empty_container_title_is_skipped():
    """`container-title: []` 或 `[""]` 是脏数据，要跳过。

    不过滤的话会冒出一个空名字的候选，前端会渲染成一行空白 ——
    用户以为加载失败。
    """
    items = [
        _item(None),
        _item(""),
        _item("Real Journal"),
    ]
    candidates = journal_suggest.suggest(title="x", client=_mock_client(items))

    assert len(candidates) == 1
    assert candidates[0].name == "Real Journal"


def test_reasons_are_human_readable():
    """理由要能读懂且可验证：条数 + 举例标题。"""
    items = [_item("Additive Manufacturing", "孔隙缺陷在线监测方法")]
    candidates = journal_suggest.suggest(title="x", client=_mock_client(items))

    reasons = candidates[0].reasons
    assert any("1 篇" in r for r in reasons)
    assert any("孔隙缺陷在线监测方法" in r for r in reasons)


def test_samples_are_limited():
    """举例最多 3 条 —— 列 20 条会把候选卡撑爆。"""
    items = [_item("J", f"Paper {i}") for i in range(10)]
    candidates = journal_suggest.suggest(title="x", client=_mock_client(items))
    assert len(candidates[0].samples) <= 3


def test_whitespace_in_names_is_normalized():
    """期刊名里的连续空白（含全角空格）合并成一个。

    Crossref 的数据里见过 `"Additive　Manufacturing"`（全角空格），
    原样展示会看起来像排版错误。
    """
    items = [_item("Additive　  Manufacturing")]
    candidates = journal_suggest.suggest(title="x", client=_mock_client(items))
    assert candidates[0].name == "Additive Manufacturing"


# ---------------------------------------------------------------------------
# 二、输入与失败
# ---------------------------------------------------------------------------


def test_empty_title_raises_400():
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        journal_suggest.suggest(title="   ")
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "QUERY_EMPTY"


def test_crossref_unreachable_raises_503_not_empty_list():
    """Crossref 挂了 → 503，**不返回空列表**。

    ## 为什么这条重要

    空列表会被前端渲染成「没有候选期刊」，那是「这篇稿子不适合任何期刊」
    的错误结论。用户会以为功能给出的答案就是这个，转身去改选题 ——
    而实际只是网络问题。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    from app.core.errors import ApiError

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as excinfo:
        journal_suggest.suggest(title="x", client=client)
    assert excinfo.value.status_code == 503
    assert excinfo.value.code == "CROSSREF_UNAVAILABLE"
    # 报错信息要给出「怎么办」
    assert "重试" in excinfo.value.message or "检索" in excinfo.value.message


def test_crossref_error_status_raises_503():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    from app.core.errors import ApiError

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as excinfo:
        journal_suggest.suggest(title="x", client=client)
    assert excinfo.value.status_code == 503


def test_malformed_response_raises_503():
    """Crossref 返回 200 但内容不是 JSON → 503，不是 500。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    from app.core.errors import ApiError

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ApiError) as excinfo:
        journal_suggest.suggest(title="x", client=client)
    assert excinfo.value.status_code == 503


# ---------------------------------------------------------------------------
# 三、查询串构造
# ---------------------------------------------------------------------------


def test_query_repeats_title_for_weight():
    """标题在查询串里出现两次（抬高权重）。

    只出现一次时，长摘要里的次要词会把结果带偏 ——
    实测「摘要写了 300 字方法细节」的稿子，返回的期刊与标题方向不符。
    """
    query = journal_suggest._query_text("增材制造缺陷监测", "这段摘要讲了很多方法细节", None)
    assert query.count("增材制造缺陷监测") == 2
    assert "方法细节" in query


def test_query_truncates_long_abstract():
    """摘要只取前 400 字（Crossref 对超长查询串返 400）。"""
    long_abstract = "字" * 2000
    query = journal_suggest._query_text("标题", long_abstract, None)
    # 标题两次 + 摘要 400 字
    assert len(query) < 500


def test_query_includes_keywords():
    query = journal_suggest._query_text("标题", None, ["激光", "钛合金"])
    assert "激光" in query
    assert "钛合金" in query


# ---------------------------------------------------------------------------
# 四、免责说明
# ---------------------------------------------------------------------------


def test_disclaimer_mentions_missing_metrics():
    """免责必须说清「没有影响因子 / 分区 / 录用率」。

    只说「仅供参考」四个字，用户不知道「参」的是什么 ——
    而这三样恰恰是他最想从「期刊推荐」里得到的。
    """
    text = journal_suggest.disclaimer()

    assert "影响因子" in text
    assert "分区" in text
    assert "录用率" in text
    # 数据来源也要说清
    assert "Crossref" in text


def test_disclaimer_does_not_claim_to_advise():
    """免责里不能出现「建议投稿」这类判断（D-19）。

    这个方法只能回答「同类工作发在哪」，回答不了「哪本好中」。
    用「建议」两个字，用户会当成录用概率的判断。
    """
    text = journal_suggest.disclaimer()
    assert "建议投稿" not in text
    # 反而要明确否掉那个误解：「不代表这些刊更可能录用」
    assert "不代表" in text and "更可能录用" in text
    # 纯文本，不带 markdown 星号（会原样渲染成两个星号）
    assert "**" not in text
