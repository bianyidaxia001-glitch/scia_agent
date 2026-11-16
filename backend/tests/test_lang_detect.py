"""原文语言检测测试。

## 守什么

1. **中文文献不能判成英文**。这是这次改动的**唯一目的** ——
   判错的后果是「对中文做英译中」，右栏变成原文的复述，看起来像功能坏了。
   所以阈值宁可偏低（容易判成中文），测试要守住这条倾向。
2. **英文文献不能判成中文**，否则对英文做中译英，读者更看不懂。
3. **短文本要返回 unknown 而不是瞎猜**。一个标题判不出语言，
   猜错会把整篇的方向带偏。
4. **空白不算进分母**。英文靠空格分词，空格占 15%—20%，
   算进去会稀释汉字比例，让「中文夹英文」更容易被判成英文。
"""

from __future__ import annotations

import pytest

from app.services.lang_detect import (
    CJK_RATIO_THRESHOLD,
    MIN_CHARS_TO_DETECT,
    cjk_ratio,
    count_cjk,
    detect_language,
    effective_chars,
    suggest_direction,
)

# ---- 语料 ----

ZH_PURE = (
    "本文以上海票据交易所成立作为准自然实验，考察金融市场一体化对企业合规的影响。"
    "研究发现，票据市场统一改革显著抑制了企业违规行为，且这一效应在财务柔性较低、"
    "环境不确定性较大以及监管距离较远的企业中更为显著。"
)

ZH_WITH_EN = (
    "本文采用 DID（Difference-in-Differences）模型，基于 2009—2023 年沪深 A 股"
    "非金融行业上市公司数据，N=3,847，控制企业与年份固定效应，标准误在企业层面聚类。"
)

EN_PURE = (
    "This paper studies the effect of financial market integration on corporate "
    "compliance, using the establishment of the Shanghai Commercial Paper Exchange "
    "as a quasi-natural experiment. We find a significant reduction in violations."
)

EN_WITH_ZH = (
    "Journal of Financial Economics (财经研究) published a paper about corporate "
    "compliance and market integration in China during the reform period."
)


class TestCountCjk:
    def test_纯中文(self) -> None:
        assert count_cjk("金融市场一体化") == 7

    def test_纯英文为零(self) -> None:
        assert count_cjk("financial market") == 0

    def test_标点不算汉字(self) -> None:
        assert count_cjk("金融，市场。") == 4

    def test_空串为零(self) -> None:
        assert count_cjk("") == 0

    def test_数字与字母不算(self) -> None:
        # 汉字只有 年 / 增 / 长，数字与 GDP 都不算
        assert count_cjk("2023年GDP增长") == 3


class TestEffectiveChars:
    def test_空格不计入(self) -> None:
        assert effective_chars("a b c") == 3

    def test_换行制表符不计入(self) -> None:
        assert effective_chars("a\nb\tc") == 3

    def test_中文无空格原样计(self) -> None:
        assert effective_chars("金融市场") == 4

    def test_空串为零(self) -> None:
        assert effective_chars("") == 0


class TestCjkRatio:
    def test_纯中文接近一(self) -> None:
        assert cjk_ratio(ZH_PURE) > 0.9

    def test_纯英文为零(self) -> None:
        assert cjk_ratio(EN_PURE) == 0.0

    def test_中文夹英文仍远高于阈值(self) -> None:
        """实测 0.458 —— 大段英文缩写与数字把比例压到一半以下，
        但仍远高于 0.15 的判定阈值，这正是阈值要定低的原因。"""
        assert cjk_ratio(ZH_WITH_EN) > 0.4

    def test_英文夹中文很低(self) -> None:
        assert cjk_ratio(EN_WITH_ZH) < 0.15

    def test_空串返回零而不是除零崩(self) -> None:
        assert cjk_ratio("") == 0.0

    def test_全是空格返回零(self) -> None:
        assert cjk_ratio("     ") == 0.0


class TestDetectLanguage:
    def test_纯中文判zh(self) -> None:
        assert detect_language(ZH_PURE) == "zh"

    def test_中文夹英文仍判zh(self) -> None:
        """关键用例：学术摘要里大段英文缩写不能把语言判成英文。"""
        assert detect_language(ZH_WITH_EN) == "zh"

    def test_纯英文判en(self) -> None:
        assert detect_language(EN_PURE) == "en"

    def test_英文夹中文判en(self) -> None:
        assert detect_language(EN_WITH_ZH) == "en"

    def test_太短返回unknown(self) -> None:
        assert detect_language("参考文献") == "unknown"

    def test_空串返回unknown(self) -> None:
        assert detect_language("") == "unknown"

    def test_刚过阈值就判zh(self) -> None:
        """边界：比例刚好超过阈值时应判中文（倾向中文，见模块说明）。"""
        # 构造：需要 40 个有效字符以上，汉字占比刚好 >= 0.15
        # 0.15 阈值 → 40 个字符里至少 6 个汉字
        text = "金融" * 4 + "abcdefghijklmnopqrstuvwxyz0123456789abcd"
        assert effective_chars(text) >= MIN_CHARS_TO_DETECT
        assert cjk_ratio(text) >= CJK_RATIO_THRESHOLD
        assert detect_language(text) == "zh"

    def test_刚好低于阈值判en(self) -> None:
        # 40 字符里 5 个汉字 → 0.125 < 0.15
        text = "金融" * 2 + "a" + "abcdefghijklmnopqrstuvwxyz0123456789abcdef"
        assert effective_chars(text) >= MIN_CHARS_TO_DETECT
        assert cjk_ratio(text) < CJK_RATIO_THRESHOLD
        assert detect_language(text) == "en"


class TestSuggestDirection:
    def test_中文建议zh2en(self) -> None:
        assert suggest_direction(ZH_PURE) == "zh2en"

    def test_英文建议en2zh(self) -> None:
        assert suggest_direction(EN_PURE) == "en2zh"

    def test_太短时退回en2zh(self) -> None:
        """判不出语言时按「要读外文文献」的主场景给默认方向。"""
        assert suggest_direction("参考文献") == "en2zh"

    def test_空串退回en2zh(self) -> None:
        assert suggest_direction("") == "en2zh"


class TestRealWorldCases:
    """用库里真实文献的片段做回归。若这些挂了，说明阈值被改坏了。"""

    def test_财经理论研究中文摘要(self) -> None:
        text = (
            "票据是企业短期资金融通的重要工具。长期以来，票据市场存在市场割裂、"
            "信息透明度低、交易效率不高、基础设施发展滞后等问题，引发了多个大案要案。"
            "建立全国统一、安全高效的票据交易平台成为防范化解重大风险的重要选择。"
        )
        assert detect_language(text) == "zh"
        assert suggest_direction(text) == "zh2en"

    def test_增材制造英文摘要(self) -> None:
        text = (
            "Selective laser melting of AlSi10Mg was investigated. The relative density "
            "increased from 96.2% to 98.4% as laser power rose from 180 W to 260 W, "
            "then decreased slightly at higher powers due to keyhole porosity."
        )
        assert detect_language(text) == "en"
        assert suggest_direction(text) == "en2zh"

    def test_中文摘要里嵌英文期刊名(self) -> None:
        text = (
            "该文发表于《Journal of Financial Economics》，研究了金融市场一体化对企业"
            "合规发展的影响，采用双重差分法识别政策效应，样本为 2009 至 2023 年 A 股上市公司。"
        )
        assert detect_language(text) == "zh"

    def test_英文摘要里嵌中文作者名(self) -> None:
        text = (
            "We cite the work of 沈伟鹏 and 戴艳娟 on financial market integration, "
            "which provides the identification strategy used in this paper for the "
            "quasi-natural experiment design."
        )
        assert detect_language(text) == "en"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("金融", "unknown"),
        ("金融" * 10, "unknown"),  # 20 字 < 40
        ("金融" * 30, "zh"),  # 60 字
    ],
)
def test_threshold_by_length(text: str, expected: str) -> None:
    """长度阈值的边界行为。"""
    assert detect_language(text) == expected
