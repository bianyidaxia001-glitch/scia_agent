"""富文本与纯文本的双形态解析（B4-11）。

## 为什么后端也需要这一层

B4-11 之后 `paper_sections.content` 里同时存在两种形态：老稿是纯文本
（`\\n\\n` 分段），新稿是 Tiptap 序列化的 HTML（`<p>` 分段）。凡是**读正文**
的地方都必须先问一次「这段是哪种」，否则会静默算出错数字：

| 位置 | 错法 |
|---|---|
| `len(section.content)` 算字数 | 把 `<p>`、`</p>`、`<strong>` 一起算进去，一章虚高上百字 |
| `content.split("\\n\\n")` 分段 | HTML 里没有空行，整章变成一个巨型段落 |
| 导出 Word 逐段加文本 | Word 里出现字面量 `<p>熔池温度</p>` |
| 参考文献 `splitlines()` | 同上 |

前端有一份对称实现 `frontend/src/utils/richText.ts`。**两份必须用同一个判据**
（开头是不是块级标签），否则会出现「前端判成富文本、后端判成纯文本」这种
一半转义一半不转义的显示。

## 为什么不用 BeautifulSoup / lxml

Tiptap 输出的标签集合是封闭的（`p/strong/em/u/s/h1-h3/ul/ol/li/blockquote/
br/code/pre`），一个 30 行的状态机就够了。引一个 HTML 解析库要它自己的
依赖与 C 扩展，而这里的输入**不是任意网页**，是自己数据库里的字段。

⚠️ 这不代表可以拿它解析外来的 HTML —— 它只做「取文本」，
不做属性剥离，也**不是**消毒器。前端 `sanitizeHtml` 才是安全边界。
"""

from __future__ import annotations

import html
import re

# Tiptap 会产出的块级容器。与前端 `richText.ts` 的 BLOCK_START 保持一致。
_BLOCK_START = re.compile(
    # `img` / `figure` 也是块级起点（B4-16c 补，与前端 richText.ts 同步）：
    # Tiptap 的 Image 是 `inline: false`，章首第一屏就是图时正文以 `<img` 开头。
    # 漏了它这段会被判成纯文本，导出 Word 里会出现字面量 `<img src="data:...">`
    r"^\s*<(p|h[1-6]|ul|ol|blockquote|pre|table|div|hr|img|figure)(\s[^>]*)?/?>",
    re.IGNORECASE,
)

# 需要在前后断开成段落的块级标签（小写）
_BLOCK_TAGS = {
    "p",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "pre",
    "li",
    "tr",
    "figure",
    "figcaption",
}

_TAG = re.compile(r"<[^>]*>")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_END = re.compile(
    r"</(p|div|h[1-6]|li|tr|blockquote|pre|figcaption)>",
    re.IGNORECASE,
)


def is_rich_html(content: str | None) -> bool:
    """判断一段正文是富文本 HTML 还是纯文本。

    判据只有一条：**开头是不是块级标签**。

    不用「含不含 `<`」：论文里写 `p < 0.05`、`a < b` 是常态，
    用 `in` 判会把这类稿子全部误判成 HTML，然后 `html_to_plain` 会把
    `< 0.05，差异显著。…` 直到下一个 `>` 之前的内容整段吃掉。

    >>> is_rich_html("<p>正文</p>")
    True
    >>> is_rich_html("回归系数 p < 0.05，显著")
    False
    >>> is_rich_html("")
    False
    """
    if not content:
        return False
    return _BLOCK_START.match(content) is not None


def html_to_plain(content: str | None) -> str:
    """HTML → 纯文本，段落之间是空行（`\\n\\n`）。

    只服务三件事：算字数、逐段导出 Word、做文本对比。**不还原排版** ——
    列表序号、缩进、对齐全部丢掉，它们在不同版本之间本来也不会变，
    留着只会让 diff 多出一堆噪音。
    """
    raw = str(content or "")
    if raw.strip() == "":
        return ""
    if not is_rich_html(raw):
        return raw.strip()

    text = _BR.sub("\n", raw)
    text = _BLOCK_END.sub("\n\n", text)
    text = _TAG.sub("", text)
    # 实体必须在**去标签之后**解码：先解码会让 `&lt;p&gt;` 变成真标签然后再被删掉
    text = html.unescape(text)
    text = text.replace("\u00a0", " ")
    # 连续块级收尾会叠出三个以上换行
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def plain_chars(content: str | None) -> int:
    """正文字数（不含标签、不算首尾空白）。

    所有「多少字」的口径都走这里。直接 `len(content)` 在富文本上会虚高，
    而这个错法**不会报错**：界面上只是显示一个偏大的数字。
    """
    return len(html_to_plain(content))


def iter_blocks(content: str | None, *, per_line: bool = False) -> list[str]:
    """正文 → 段落列表，给 `python-docx` 逐段 `add_paragraph` 用。

    `per_line=True` 用于参考文献章：每行一条 `[n] ...`，按空行切会把
    一整串参考文献挤成一个巨型段落，行距全乱。
    """
    raw = str(content or "")
    if raw.strip() == "":
        return []

    text = html_to_plain(raw) if is_rich_html(raw) else raw.strip()

    if per_line:
        return [line.strip() for line in text.splitlines() if line.strip()]

    # 纯文本口径是「`\n\n` 分段、段内 `\n` 换行」。富文本经 html_to_plain 后
    # 也是这个口径（块级收尾被替换成 `\n\n`），所以这里两条路合并
    blocks = [block.strip() for block in re.split(r"\n{2,}", text)]
    return [block for block in blocks if block != ""]
