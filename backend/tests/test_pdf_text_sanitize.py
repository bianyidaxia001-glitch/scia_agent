"""PDF 抽取文本的清洗（2026-12-08）。

## 为什么这组用例重要

B8 验收导入 50 篇素材时，有 1 篇返回 **HTTP 500**：

```
UnicodeEncodeError: 'utf-8' codec can't encode character '\\ud835'
in position 363: surrogates not allowed
```

根因：那篇论文含数学斜体 *f*（U+1D453），`pypdf` 把它抽成了
**孤立代理字符**（U+1D835，代理对的高位单独出现）。Python 的 `str`
能存孤立代理，但写 SQLite / 编码 UTF-8 时必抛。

后果不是「少几个符号」，而是**整篇文献导入失败** ——
记录建了、文件存了、分块 0 条，而前端只看到一个 500。

## 这组用例守什么

1. 孤立代理必须被清掉（否则同一篇文献永远导不进来）；
2. **合法的**代理对（star 面字符：数学符号、emoji）必须保住 ——
   一刀切 `errors="ignore"` 会把 `𝑓(x)` 变成 `(x)`；
3. 清洗必须幂等（重复调用结果不变），因为抽取路径可能被多次调用。
"""

from __future__ import annotations

import pytest

from app.services.metadata.pdf import sanitize_pdf_text


def _lone_high() -> str:
    """一个孤立的高位代理（U+D835）—— 就是实测那篇论文里出现的东西。"""
    return chr(0xD835)


def _lone_low() -> str:
    return chr(0xDC53)


def test_lone_high_surrogate_is_replaced():
    """孤立高位代理被替换成 U+FFFD，且结果可编码 UTF-8。"""
    out = sanitize_pdf_text(f"The function {_lone_high()} is italic")
    assert _lone_high() not in out
    # 能编码是这条的**唯一硬要求**：编码不了就无法入库
    out.encode("utf-8")


def test_lone_low_surrogate_is_replaced():
    """孤立低位代理同样处理。"""
    out = sanitize_pdf_text(f"tail {_lone_low()} here")
    assert _lone_low() not in out
    out.encode("utf-8")


@pytest.mark.parametrize(
    "text",
    [
        "普通的英文句子，没有特殊字符",
        "中文摘要：激光功率对致密度的影响",
        "Mixed 中英 mixed 123 ± 0.5%",
        "",
    ],
)
def test_normal_text_is_untouched(text: str):
    """普通文本原样返回 —— 清洗不能顺手改标点或空白。"""
    assert sanitize_pdf_text(text) == text


def test_legal_star_plane_char_is_preserved():
    """**合法的** U+1D453（数学斜体 f）必须保住。

    这条是防「一刀切删掉所有非 ASCII」—— 那种修法会让公式变成乱码，
    而用户的论文里公式是正文的一部分，不是装饰。
    """
    text = "The function \U0001d453(x) is italic"
    out = sanitize_pdf_text(text)
    assert "\U0001d453" in out, "数学符号被误删"
    out.encode("utf-8")


def test_emoji_is_preserved():
    """emoji 也是 star 面字符，同样是合法代理对，不能被误伤。"""
    text = "结论成立 ✅ 数据可靠"
    out = sanitize_pdf_text(text)
    assert "✅" in out


def test_is_idempotent():
    """幂等：清洗过的文本再洗一次结果不变。

    抽取路径可能被重复调用（元数据推断 + 全文抽取各一次），
    不幂等会让「洗过一次的内容」在第二次变成别的样子。
    """
    once = sanitize_pdf_text(f"a {_lone_high()} b 数学 \U0001d453 ✅")
    twice = sanitize_pdf_text(once)
    assert once == twice


def test_empty_and_none_like():
    """空串直接返回，不抛。"""
    assert sanitize_pdf_text("") == ""


def test_whole_text_stays_encodable():
    """混合了多种问题字符的长文本，清洗后必须整体可编码。

    这条对应真实场景：一篇 PDF 里既有多处数学符号，
    又有个别抽坏的代理，还有中文与标点。
    """
    messy = (
        "摘要：本文研究激光功率对致密度的影响。\n"
        f"参数设置为 {_lone_high()}200 W 与 800 mm/s。\n"
        "公式 \U0001d453(x) = \U0001d45d(\U0001d465) 描述孔隙分布。\n"
        "结论：致密度达 99.2% ✅\n"
    )
    out = sanitize_pdf_text(messy)
    out.encode("utf-8")  # 不抛即通过
    assert "摘要" in out
    assert "\U0001d453" in out
