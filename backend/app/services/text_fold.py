"""PDF 折行还原（文本层归一化的公共前置步骤）。

## 为什么单独一个模块

两条链路都需要这次还原，而且必须**用同一套规则**：

- 分块（`chunking`）：分块是检索与引用溯源的最小单位，块文本里带着
  「［/收稿日期/］/2025-12-16」这种碎片，检索片段读不成句、喂给模型的
  上下文也被噪声占掉一半；
- 逐段对照翻译（`translate`）：左右对照的段落边界如果落在半句话上，
  右栏译文就没法对齐。

放在两个模块各写一遍一定会漂移（改了一处忘了另一处），所以集中在这里。

## 规则

PDF 的文本层是**按视觉行**输出的，一行一个 `\\n`。所以：

1. **单个换行**不是段落边界，是排版折行 → 接回同一行；
2. **空行**才是段落边界（抽取结果里段落之间通常是空行）。

接续时怎么连接，见 `join_wrapped`：

- 英文断词（行尾 `-` + 下一行小写字母）→ 去掉连字符直接接（`trans-` + `parency`）；
- 中文与中文之间 → 不加空格（中文本来没有词间空格）；
- 其余 → 加一个空格（英文单词之间必须有空格）。
"""

from __future__ import annotations


def is_cjk(char: str) -> bool:
    """判断是否中日韩表意文字或全角标点（用于决定接续时要不要加空格）。"""
    if not char:
        return False
    code = ord(char)
    return (
        0x3000 <= code <= 0x303F  # CJK 标点
        or 0x4E00 <= code <= 0x9FFF  # 统一表意文字
        or 0xFF00 <= code <= 0xFFEF  # 全角符号
    )


def join_wrapped(prev: str, nxt: str) -> str:
    """把折行的下一行接到上一行末尾，返回合并后的整行。"""
    if not prev:
        return nxt
    if not nxt:
        return prev
    if prev.endswith("-") and nxt[:1].islower():
        # 英文断词：information trans- / parency → information transparency
        return prev[:-1] + nxt
    if is_cjk(prev[-1]) or is_cjk(nxt[0]):
        return prev + nxt
    return f"{prev} {nxt}"


def unfold_pdf_lines(text: str) -> str:
    """把 PDF 每行一个 `\\n` 的硬折行还原成自然段落，段落之间用空行分隔。

    幂等：已经还原过的文本再跑一遍，结果不变（空行仍是空行、
    单换行已被消除）。
    """
    if not text:
        return ""

    paragraphs: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            paragraphs.append("")  # 空行 = 段边界
            continue
        if paragraphs and paragraphs[-1]:
            paragraphs[-1] = join_wrapped(paragraphs[-1], line)
        else:
            paragraphs.append(line)
    return "\n\n".join(item for item in paragraphs if item)
