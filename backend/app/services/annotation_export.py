"""标注导出（B3-16）：把一篇文献下**我的**标注整理成 Markdown。

## 为什么导出在后端拼，而不是前端拼字符串

1. **「导出文件」与「存为笔记」必须是同一份文本**。前端拼一份、后端拼一份，
   两处措辞迟早分叉 —— 用户在笔记里看到的和下载到本地的不是同一件事。
2. 存为笔记有 20000 字上限（`services.notes.MAX_CONTENT_CHARS`），超限要按
   **整条标注**截断并写明丢了几条。这套逻辑必须能单测；放前端就只能靠开浏览器点。
3. 导出的 Markdown 是**长期数据**：学生会把它贴进论文草稿、Obsidian、给导师看。
   格式一旦定了，以后改版要保证旧导出仍可读 —— 放在服务端比散在组件里可维护。

## 输出结构

```markdown
# 标注汇总 · 激光选区熔化的缺陷研究

- 标注：5 条，涉及 3 页
- 导出：2026-12-05 13:52

## 第 1 页

### 1. 高亮（黄）

> 原文第一行
> 原文第二行

**备注**：这段和我的实验现象相反

### 2. 区域框选（蓝）

_（区域框选，没有选中文字）_

**备注**：这张图的坐标轴单位要核对
```

**页码用二级标题、每条标注用三级标题**：导进 Obsidian / Typora 后目录里先看到页、
再看到条，和「翻到第几页找那句话」的阅读顺序一致；反过来（每条一级）会让目录
被 40 条标注占满，页与页的边界反而看不见。

## 原文为什么是引用块

Markdown 里 `>` 是唯一能稳定区分「别人写的原文」与「我写的备注」的语法：
换成普通段落，导出后读者分不清哪句是论文里的、哪句是批注。

## 为什么页码只来自 `annotation.page`，不再读一次 PDF

不为了导出去解析几 MB 的 PDF 取页数：标注的页码在创建时就存下了，
它是「凭记忆回到原文」的辅助物。真按 PDF 页数校验，代价是每次导出几秒钟，
收益只是拦住一个用户自己填错、且一眼能看出来的页码。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.models.annotation import DocumentAnnotation
from app.models.document import Document

#: 与 `services.notes.MAX_CONTENT_CHARS` 同源。两边不一致时会出现
#: 「拼出来 20050 字 → 存笔记 413」这种用户无法理解也不可修复的失败。
MAX_NOTE_CHARS = 20000

#: 形态名 → 中文。与前端 `utils/annotationCoords.ts` 的 `ANNOTATION_KINDS` 同口径，
#: 两边不一致会让下载的文件与界面说两套话。
KIND_LABELS: dict[str, str] = {
    "highlight": "高亮",
    "underline": "下划线",
    "strikeout": "删除线",
    "area": "区域框选",
    "note": "便签",
}

#: 颜色名 → 中文单字。与前端 `ANNOTATION_COLORS` 同口径。
COLOR_LABELS: dict[str, str] = {
    "yellow": "黄",
    "green": "绿",
    "blue": "蓝",
    "pink": "粉",
    "gray": "灰",
}

#: Windows / macOS 都不接受的文件名字符。标题来自第三方题录，
#: 出现 `:`（副标题）、`/`（「A/B 对比」）、`?` 都是常态。
_ILLEGAL_FILENAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


@dataclass(frozen=True)
class AnnotationDigest:
    """一篇文献的标注 Markdown，拆成「页眉 + 每条一块」。

    拆块不是为了好看：存笔记超限时要**整条整条地丢**。先拼成一整段字符串
    再按 `\\n### ` 回切，会把「第 3 页」小标题与它的第一条切成两半。
    """

    header: str
    blocks: tuple[str, ...]
    total: int
    pages: int

    @property
    def text(self) -> str:
        return self.header + "".join(self.blocks)


def render(
    document: Document,
    annotations: list[DocumentAnnotation],
    *,
    generated_at: datetime | None = None,
) -> AnnotationDigest:
    """把标注渲染成可导出的 Markdown 摘要。

    入参顺序不参与语义：函数内部**按页码稳定排序**（同页保持传入顺序，
    即接口的 `created_at` 升序）。调用方从别的查询拿到乱序也不会导出乱序文件。
    """
    ordered = sorted(annotations, key=lambda item: item.page)
    title = (document.title or "").strip() or "未命名文献"
    pages = len({item.page for item in ordered})
    moment = generated_at or datetime.now()

    header = (
        f"# 标注汇总 · {title}\n"
        f"\n"
        f"- 标注：{len(ordered)} 条，涉及 {pages} 页\n"
        f"- 导出：{moment:%Y-%m-%d %H:%M}\n"
    )

    blocks: list[str] = []
    last_page: int | None = None
    for index, item in enumerate(ordered, start=1):
        parts: list[str] = []
        if item.page != last_page:
            # 页码小标题只在该页第一条前出现一次，不是每条都带
            parts.append(f"\n## 第 {item.page} 页\n")
            last_page = item.page

        kind = KIND_LABELS.get(item.kind, item.kind)
        color = COLOR_LABELS.get(item.color, item.color)
        parts.append(f"\n### {index}. {kind}（{color}）\n")

        body: list[str] = []
        text = (item.text or "").strip()
        if text:
            body.append(_blockquote(text))
        elif item.kind == "area":
            # 区域框的是图，本来就没有文字；写清楚是「没有」而不是「导出丢了」
            body.append("_（区域框选，没有选中文字）_")
        elif item.kind != "note":
            # 便签的正文就是备注，不再补一句占位
            body.append("_（没有记录原文）_")

        comment = (item.comment or "").strip()
        if comment:
            body.append(f"**备注**：{comment}")
        elif item.kind == "note":
            # schema 挡了空便签，这里兜的是加约束之前的旧数据
            body.append("_（空便签）_")

        if not body:  # pragma: no cover - 五种形态都有兜底，理论到不了
            body.append("_（空标注）_")

        parts.append("\n" + "\n\n".join(body) + "\n")
        blocks.append("".join(parts))

    return AnnotationDigest(header=header, blocks=tuple(blocks), total=len(ordered), pages=pages)


def build_markdown(
    document: Document,
    annotations: list[DocumentAnnotation],
    *,
    generated_at: datetime | None = None,
) -> str:
    """完整 Markdown（下载用）。不做任何长度限制。"""
    return render(document, annotations, generated_at=generated_at).text


def clamp_for_note(
    digest: AnnotationDigest, *, limit: int = MAX_NOTE_CHARS
) -> tuple[str, int]:
    """把摘要裁到笔记的字数上限内，返回 `(内容, 收录条数)`。

    ## 只按整条丢，不切半条

    `document_notes.content` 是给人读的。切成半个引用块，读者看到的是
    一句没有下文的原文，且**没有任何迹象**表明它被截断了 —— 比少几条更糟。

    ## 为什么末尾一定写一句

    下载文件不受限、笔记受限。如果不在笔记里写明「只收录了前 K 条」，
    用户会以为标注就这么多，回头对着笔记写论文时漏掉自己划过的重点。
    """
    full = digest.text
    if len(full) <= limit:
        return full, digest.total

    # 预留尾巴的长度。included 用 total 取上界，保证「实际更短」，
    # 不会出现「算着 20000、加上尾巴变 20080」再被 413 挡回来。
    reserve = len(_truncation_note(digest.total, digest.total))
    kept: list[str] = []
    used = len(digest.header)
    for block in digest.blocks:
        if used + len(block) + reserve > limit:
            break
        kept.append(block)
        used += len(block)

    included = len(kept)
    return digest.header + "".join(kept) + _truncation_note(digest.total, included), included


def note_title(document: Document) -> str:
    """存成笔记时用的标题。

    格式「标注汇总 · 文献名」：`utils/notes.ts` 里从标题反解文献名的分隔符
    就是 ` · `，换个分隔符会让「我的痕迹」把文献名显示成「标注汇总」。
    """
    title = (document.title or "").strip() or "未命名文献"
    return f"标注汇总 · {title}"[:200]


def export_filename(document: Document, *, now: datetime | None = None) -> str:
    """下载文件名：`文献名-标注-20261205.md`。

    标题截 60 字：Windows 路径上限 260 字符，中文标题本身可能就有 100 多字，
    再加上浏览器自动加的 `(1)` 后缀，长标题会直接下载失败。
    """
    title = (document.title or "").strip() or "文献"
    safe = _ILLEGAL_FILENAME.sub("_", title).strip(" ._")[:60] or "文献"
    moment = now or datetime.now()
    return f"{safe}-标注-{moment:%Y%m%d}.md"


def _blockquote(text: str) -> str:
    """逐行加 `> `。空行写成 `>`，否则引用块会在段间断开。"""
    return "\n".join(("> " + line).rstrip() for line in text.splitlines())


def _truncation_note(total: int, included: int) -> str:
    if included <= 0:
        return (
            "\n\n---\n\n"
            f"> 篇幅所限，本笔记未收录标注正文（共 {total} 条）。"
            "完整内容请用「导出 MD」保存到本地。\n"
        )
    return (
        "\n\n---\n\n"
        f"> 篇幅所限，本笔记只收录了前 {included} 条标注（共 {total} 条）。"
        "完整内容请用「导出 MD」保存到本地。\n"
    )
