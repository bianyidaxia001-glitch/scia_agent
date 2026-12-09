"""论文版式模板（B4-9）。

## 为什么是「一份配置，三处消费」

模板同时被三个地方用到：

| 消费者 | 用到什么 |
|---|---|
| Word 导出（`paper_export.to_docx`） | 页面尺寸、页边距、字号、行距、首行缩进、页眉页脚 |
| 预览分屏（B4-10，前端） | 同一套数值，换算成 CSS |
| 「模板」选择界面 | 名称、说明、关键参数 |

若前端自己写一份、后端自己写一份，两处必然分叉 —— 而且分叉**不报错**：
导出的 Word 是 1.5 倍行距，预览显示 1.25 倍，用户照着预览排版、
交上去发现页数不对。所以定义只在后端，前端通过
`GET /papers/templates` 取同一份数据（B4-10 的预览直接吃它）。

## 为什么不是「可自定义模板」

计划表要的是「3 套内置」。让用户自己调页边距会引入三个问题：
① 需要一套表单 + 校验 + 存储；② 调错了没人拦（比如左右边距加起来超过页宽）；
③ 真正的自定义模板是 `.docx` 上传 + 样式映射，那是另一个量级的工程。
内置三套覆盖「学位论文 / 中文期刊 / 英文期刊」三类真实场景，够用。

## 三套各自的依据

- **学位论文**：国内高校研究生院模板的公约数 —— A4、上下 2.5–3cm、
  正文小四（12pt）、行距 1.5、首行缩进 2 字符、页脚居中页码。
- **中文期刊**：多数中文核心期刊投稿要求 —— A4、页边距 2–2.5cm、
  正文五号（10.5pt）、行距 1.25、页眉带篇名。比学位论文紧凑（版面费按页算）。
- **英文期刊**：Elsevier / Springer 投稿常见的 double-space 稿 ——
  A4、1 英寸边距、10pt Times New Roman、行距 2.0、首行缩进 0.5 英寸。
  **投稿稿普遍要求双倍行距**（方便审稿人批注），这与最终排版不同。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class PaperTemplate:
    """一套版式参数。单位统一用毫米与磅，前端自行换算成 px / em。"""

    key: str
    label: str
    #: 一句话说明「什么时候用它」，显示在模板选择界面上
    description: str
    #: 版式细节的补充说明（可选，有的模板没有额外要讲的）
    note: str = ""

    # ---- 页面（mm）----
    page_width_mm: float = 210.0  # A4
    page_height_mm: float = 297.0
    margin_top_mm: float = 25.0
    margin_bottom_mm: float = 25.0
    margin_left_mm: float = 25.0
    margin_right_mm: float = 25.0

    # ---- 正文 ----
    #: 中文字体名（Word 的 eastAsia）。英文字体单独给，混排才不会一半宋体一半 Calibri
    body_font_cn: str = "宋体"
    body_font_latin: str = "Times New Roman"
    body_size_pt: float = 10.5
    #: 行距倍数（1.0 = 单倍）。用倍数而不是固定磅值：固定磅值在字号变了之后会挤
    line_spacing: float = 1.5
    #: 首行缩进几个字符。0 = 不缩进（英文期刊常不缩进或只缩进 0.5 英寸）
    first_line_indent_chars: float = 2.0
    #: 段后间距（pt）。学术排版通常不加段间距，靠缩进与行距区分段落
    space_after_pt: float = 0.0

    # ---- 标题 ----
    title_font_cn: str = "黑体"
    title_size_pt: float = 18.0
    heading_font_cn: str = "黑体"
    #: 一级标题（章节标题）字号
    heading_size_pt: float = 15.0
    #: 标题段前段后（pt）
    heading_space_before_pt: float = 12.0
    heading_space_after_pt: float = 6.0

    # ---- 页眉页脚 ----
    #: 页眉文字。`{title}` 会被替换成论文标题；空串 = 不要页眉
    header_text: str = ""
    #: 页脚是否放页码。学位论文与期刊稿都要
    footer_page_number: bool = True

    def as_public(self) -> dict[str, Any]:
        """给接口用的字典。dataclass → dict，键名与字段一致。"""
        return asdict(self)

    def content_width_mm(self) -> float:
        """版心宽度。预览分屏按它算 CSS 宽度。"""
        return round(self.page_width_mm - self.margin_left_mm - self.margin_right_mm, 2)


#: 三套内置模板。顺序即界面展示顺序（最常用的中文期刊排第二 ——
#: 第一给学位论文，因为这是研究生用得最正式的一份）
TEMPLATES: tuple[PaperTemplate, ...] = (
    PaperTemplate(
        key="thesis_cn",
        label="学位论文",
        description="国内高校研究生学位论文的通行格式：A4、正文小四宋体、1.5 倍行距、首行缩进 2 字符",
        note="页边距按「上 3 / 下 2.5 / 左 3 / 右 2.5 cm」——多数院校模板在这一档；各校细则不同，导出后按本校要求微调即可",
        margin_top_mm=30.0,
        margin_bottom_mm=25.0,
        margin_left_mm=30.0,
        margin_right_mm=25.0,
        body_size_pt=12.0,
        line_spacing=1.5,
        first_line_indent_chars=2.0,
        title_size_pt=22.0,
        heading_size_pt=16.0,
        header_text="",
        footer_page_number=True,
    ),
    PaperTemplate(
        key="journal_cn",
        label="中文期刊",
        description="中文核心期刊投稿格式：A4、正文五号宋体、1.25 倍行距、页眉带篇名",
        note="比学位论文紧凑 —— 期刊版面费按页算，投稿稿通常要求尽量少页数",
        margin_top_mm=25.0,
        margin_bottom_mm=25.0,
        margin_left_mm=20.0,
        margin_right_mm=20.0,
        body_size_pt=10.5,
        line_spacing=1.25,
        first_line_indent_chars=2.0,
        title_size_pt=18.0,
        heading_size_pt=14.0,
        header_text="{title}",
        footer_page_number=True,
    ),
    PaperTemplate(
        key="journal_en",
        label="英文期刊",
        description="英文期刊投稿稿：A4、1 英寸页边距、10pt Times New Roman、双倍行距",
        note="投稿稿普遍要求双倍行距（方便审稿人批注）；最终排版由期刊决定，不必在这里对齐",
        margin_top_mm=25.4,
        margin_bottom_mm=25.4,
        margin_left_mm=25.4,
        margin_right_mm=25.4,
        body_font_cn="宋体",
        body_font_latin="Times New Roman",
        body_size_pt=10.0,
        line_spacing=2.0,
        first_line_indent_chars=0.0,
        title_size_pt=18.0,
        heading_size_pt=14.0,
        header_text="",
        footer_page_number=True,
    ),
)

#: 没选模板时用哪套。选中文期刊：这是「要交出去」的最常见场景，
#: 且它的页边距最小、字数相同时页数最少 —— 用户第一眼看到的东西最接近成品
DEFAULT_TEMPLATE_KEY = "journal_cn"

_BY_KEY: dict[str, PaperTemplate] = {item.key: item for item in TEMPLATES}


def get_template(key: str | None) -> PaperTemplate:
    """按 key 取模板；未知或未设置时返回默认。

    ## 为什么未知 key 不报错

    `template_key` 存在 `paper_drafts` 列里，可能是老数据（没有这一列时导出过）、
    也可能是手改的。**取不到就退回默认**比抛错好：导出是「把内容给你」这个动作，
    不应该因为一个版式参数不认识就整个失败。若真要严格，界面上的「当前模板」
    会显示成默认那套，用户看得见。

    校验「用户提交的 key 是否合法」放在**更新接口**（`update_draft`），
    那是唯一有人输入的地方 —— 在那里报 400 才有意义。
    

    **读**：模板只读，无写路径。
    """
    text = str(key or "").strip()
    return _BY_KEY.get(text, _BY_KEY[DEFAULT_TEMPLATE_KEY])


def is_known_key(key: str) -> bool:
    return key in _BY_KEY


def list_templates() -> list[dict[str, Any]]:
    """接口用：三套模板的完整参数 + 版心宽度。"""
    return [{**item.as_public(), "content_width_mm": item.content_width_mm()} for item in TEMPLATES]
