"""摘要补齐脚本的纯函数用例（不联网）。

覆盖点：JATS/HTML 去标签与空白压缩、arXiv/OpenAlex 内容清洗、OpenAlex 倒排索引还原、
以及最关键的「上游确实没有摘要」与「请求失败」的分类（失败绝不伪装成没有）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backfill_abstracts as backfill  # noqa: E402


def test_clean_abstract_strips_markup_and_prefix() -> None:
    """JATS 标签、实体与 arXiv 的 'Abstract:' 前缀都要清掉。"""
    raw = "<jats:p>Abstract: We study &amp; report porosity in LPBF.</jats:p>"
    assert backfill._clean_abstract(raw) == "We study & report porosity in LPBF."
    assert backfill._clean_abstract(None) == ""
    assert backfill._clean_abstract("   ") == ""


def test_openalex_inverted_index_is_reconstructed_in_order() -> None:
    """OpenAlex 的 abstract_inverted_index（词 → 位置数组）需按位置还原成原文顺序。"""
    payload = {
        "abstract_inverted_index": {
            "Laser": [0],
            "powder": [1, 5],
            "bed": [2],
            "fusion": [3],
            "porosity": [4],
            "matters": [6],
        }
    }
    assert backfill._openalex_abstract(payload) == "Laser powder bed fusion porosity powder matters"
    assert backfill._openalex_abstract({}) == ""
    assert backfill._openalex_abstract({"abstract_inverted_index": None}) == ""


def test_classify_separates_upstream_missing_from_failures() -> None:
    """只有全部来源都明确「没有摘要」才算上游缺失；限流/超时/解析失败必须计入失败。"""
    assert backfill._classify("") == "missing"
    assert backfill._classify("crossref 记录无 abstract 字段；openalex 记录无摘要") == "missing"
    assert backfill._classify("crossref 无该 DOI 记录") == "missing"
    assert backfill._classify("crossref 限流（HTTP 429）") == "failed"
    assert backfill._classify("crossref 记录无 abstract 字段；openalex 限流（HTTP 429）") == "failed"
    assert backfill._classify("arxiv 响应无法解析") == "failed"


def test_stats_reports_failures_separately() -> None:
    """统计口径：成功、上游缺失、失败分别计数，失败原因逐类汇总。"""
    stats = backfill.Stats()
    stats.filled += 1
    stats.empty_at_source += 1
    stats.fail("crossref 限流（HTTP 429）")
    stats.fail("crossref 限流（HTTP 429）")
    stats.fail("openalex HTTP 500")

    assert stats.filled == 1
    assert stats.failed == 3
    assert stats.errors["crossref 限流（HTTP 429）"] == 2
    assert stats.errors["openalex HTTP 500"] == 1
