"""成果展示与 PPT（菜单 #11）的请求/响应模型。

## 为什么是「策展」而不是「自动汇总」

成果看板要一页看到论文/研究点/实验/图表四类。前三类分散在三张表，第四类只是文件引用。
但「哪些成果值得拿出来展示」本身就是需要人工判断的事 —— 不是所有实验都该进组会 PPT。
因此 `achievement` 是一张**策展表**：用户手动把某项产出提名为一条成果，
自己写展示措辞、排展示顺序、决定是否进 PPT。

## 数据来源的诚实标注

`source_kind` 说明这条成果的数据是「用户手填」还是「从已有记录引用」。
PPT 导出时会一并写入备注页，避免演示时说不清「这个数字哪来的」。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.research import AchievementKind


class Highlight(BaseModel):
    """一个关键数据点，PPT 里直接引用。"""

    label: str = Field(min_length=1, max_length=100, description="指标名，如「抗拉强度」")
    value: str = Field(min_length=1, max_length=100, description="值，如「420 MPa」")
    source: str | None = Field(
        default=None, max_length=200, description="数据出处，如某文献或本次实验"
    )


class AchievementCreateRequest(BaseModel):
    """提名为一条成果。"""

    kind: AchievementKind = Field(default=AchievementKind.other, description="成果类型")
    title: str = Field(min_length=1, max_length=300, description="展示用标题")
    description: str | None = Field(default=None, max_length=5000, description="说明")
    document_id: uuid.UUID | None = Field(default=None, description="关联文献")
    paper_draft_id: uuid.UUID | None = Field(default=None, description="关联论文草稿")
    experiment_record_id: uuid.UUID | None = Field(
        default=None, description="关联实验记录"
    )
    figure_key: str | None = Field(default=None, max_length=512, description="图表文件键")
    highlights: list[Highlight] = Field(
        default_factory=list, description="关键数据点"
    )
    include_in_ppt: bool = Field(default=True, description="是否进组会 PPT")
    display_order: int = Field(default=0, description="展示顺序，小的在前")
    #: 所属课题（B2-9）。不传 = 未分类。create 走 model_dump → ORM，字段会自动带上。
    project_id: uuid.UUID | None = Field(default=None, description="所属研究方向")


class AchievementUpdateRequest(BaseModel):
    """修改成果。只更新显式传入的字段。"""

    kind: AchievementKind | None = None
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    document_id: uuid.UUID | None = None
    paper_draft_id: uuid.UUID | None = None
    experiment_record_id: uuid.UUID | None = None
    figure_key: str | None = Field(default=None, max_length=512)
    highlights: list[Highlight] | None = None
    include_in_ppt: bool | None = None
    display_order: int | None = None
    #: 所属课题。传 null 表示移回未分类（`exclude_unset` 保证「不传」等于「不改」）
    project_id: uuid.UUID | None = None


class AchievementPublic(BaseModel):
    """一条成果。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    #: 所属课题（B2-9）。前端用它标「属于哪个方向」、也用它做乐观更新后的对齐
    project_id: uuid.UUID | None = None
    kind: AchievementKind
    kind_label: str = ""
    title: str
    description: str | None = None
    document_id: uuid.UUID | None = None
    paper_draft_id: uuid.UUID | None = None
    experiment_record_id: uuid.UUID | None = None
    figure_key: str | None = None
    highlights: list[dict[str, Any]] = Field(default_factory=list)
    include_in_ppt: bool = True
    display_order: int = 0
    created_at: datetime
    updated_at: datetime
    source_kind: str = Field(
        default="manual",
        description="manual=手填；linked=引用了已有记录（论文/文献/实验）",
    )


class AchievementGroup(BaseModel):
    """按类型分组的一格。"""

    kind: AchievementKind
    label: str
    count: int
    items: list[AchievementPublic] = Field(default_factory=list)


class AchievementBoard(BaseModel):
    """成果看板：一页看到全部。"""

    total: int = 0
    ppt_count: int = Field(default=0, description="标记进 PPT 的数量")
    groups: list[AchievementGroup] = Field(default_factory=list)
    empty_kinds: list[dict[str, str]] = Field(
        default_factory=list, description="暂无数据的类型，前端提示去添加"
    )


class PptExportRequest(BaseModel):
    """导出组会 PPT。"""

    title: str = Field(
        default="科研进展汇报", max_length=200, description="封面标题"
    )
    subtitle: str | None = Field(default=None, max_length=200, description="副标题")
    only_include_in_ppt: bool = Field(
        default=True, description="只导出标记了「进 PPT」的成果"
    )
    kinds: list[AchievementKind] = Field(
        default_factory=list, description="只导出这些类型；为空则全部"
    )
    theme: str = Field(
        default="academic_blue",
        max_length=32,
        description=(
            "配色主题：academic_blue（默认）/ mono（打印省墨）/ dark（暗室投影）/ school（校色，待 VI 手册）"
        ),
    )


class PptOutlineRequest(BaseModel):
    """按大纲制作 PPT（D6）。

    与 `PptExportRequest` 的区别：那个从成果看板取条目，这个**只吃手写大纲**。
    不合成一个接口的原因：导出要求「有成果」，制作不要求 —— 混在一起会让
    用户在什么都没有时点导出、拿到 400。
    """

    title: str = Field(default="科研进展汇报", max_length=200, description="封面标题")
    subtitle: str | None = Field(default=None, max_length=200, description="副标题")
    author: str | None = Field(default=None, max_length=100, description="汇报人，可空")
    outline: str = Field(
        max_length=20000,
        description=(
            "大纲正文。支持三种节标题写法（一、/ 1. / #），条目用 - 或 • 开头；"
            "不带序号时按「短句当标题、长句当条目」自动判断。"
            "**可以为空**：选了模板且大纲为空时，按模板生成骨架（B5-26）"
        ),
    )
    theme: str = Field(
        default="academic_blue", max_length=32, description="配色主题，同导出接口"
    )
    template: str = Field(
        default="",
        max_length=32,
        description=(
            "学术模板：group-meeting（组会）/ proposal（开题）/ defense（答辩）。"
            "留空表示自由大纲，不套模板"
        ),
    )
    figures: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=20,
        description=(
            "要嵌进 PPT 的图片 **id**（`GET /figures` 返回的 id，不是存储键）。"
            "按顺序分配给大纲里的「图1」「图2」条目；匹配不上的会跳过并提示（B5-27）"
        ),
    )


class PptExportAvailability(BaseModel):
    """PPT 导出能力自检。

    `python-pptx` 没装时明确说没装，不能假装导出成功给一个空文件。
    """

    available: bool
    reason: str = ""
    how_to_fix: str = ""
    candidate_count: int = Field(default=0, description="将导出多少条成果")


class MaterialPick(BaseModel):
    """用户手动勾选的起稿材料（A5）。

    ## 为什么是"用户勾"而不是"系统自动挑已读"

    系统里**没有"文献已读"这个概念**：`documents` 无 `read_at` 字段，
    `document_notes` / `document_annotations` 在演示库都是 0 行。
    照"自动挑本周已读"做，上线第一天必定挑不出东西、生成一段空话 ——
    而空话比没有更糟，用户会认为这个功能是假的。

    组会稿的关键不是"帮我找材料"，是**"我要讲什么"**，那个判断只有当事人有。
    """

    experiment_record_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=30,
        description="要讲的实验记录 id。按传入顺序讲",
    )
    document_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=30,
        description="要讲的文献 id。排在实验记录之后",
    )


class ScriptRequest(BaseModel):
    """生成组会讲解稿。"""

    material: MaterialPick | None = Field(
        default=None,
        description=(
            "从用户勾选的材料起稿（A5）。**不传则走旧路径**（从成果看板取），"
            "这样老前端与脚本的行为一字不变"
        ),
    )

    focus: str = Field(
        default="",
        max_length=200,
        description="本次汇报要重点讲什么。留空则按成果清单顺序讲",
    )
    only_include_in_ppt: bool = Field(
        default=False,
        description="只讲标记了「进 PPT」的成果。组会汇报通常讲的就是这些",
    )
    project_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "把这一版归到哪个课题。不传 = 未分类。"
            "前端生成时会带上当前课题，否则切到该课题后看不到自己刚生成的稿子"
        ),
    )


class ScriptSummary(BaseModel):
    """版本列表里的一行（B5-25）。

    **故意不含正文**：列表只用来选版本，正文按需调详情接口取。
    20 条 × 600 字全塞进列表响应里，用户点开一个 200KB 的 JSON 只为了
    看 3 个标题 —— 而这类浪费在演示机的 4G 内存上看不出，只是慢。
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    focus: str = Field(default="", description="生成时填的汇报重点")
    only_include_in_ppt: bool = False
    char_count: int = 0
    estimated_minutes: float = 0.0
    covered_count: int = 0
    model: str | None = None
    project_id: uuid.UUID | None = None
    created_at: datetime


class ScriptDetail(ScriptSummary):
    """一个版本的完整内容（生成接口与详情接口都用它）。"""

    script: str = Field(default="", description="讲解稿正文")
    opening: str = Field(default="", description="开场那一句")
    highlights: list[str] = Field(default_factory=list, description="依次讲了哪几块")
    disclaimer: str = Field(
        default="稿子里的数字均来自成果条目，未补充额外数据；正式汇报前请自行核对",
        description="硬性免责标注，前端必须展示",
    )


class ScriptVersionPage(BaseModel):
    """版本列表（不分页：单个用户一学期也就几十版）。"""

    items: list[ScriptSummary] = Field(default_factory=list)
    total: int = 0


# ---------------------------------------------------------------- PPT 修改（D7）

class PptOperation(BaseModel):
    """一条 PPT 修改操作。

    用「列表 + 顺序应用」而不是多个独立接口：一次上传改一轮，
    中间不落盘。拆成多接口的话前端要维护中间文件、反复上传下载。
    """

    kind: Literal[
        "replace_text", "delete_slides", "reorder", "set_accent", "set_notes"
    ] = Field(..., description="操作类型")
    old: str | None = Field(default=None, description="replace_text：被替换的文字")
    new: str | None = Field(default=None, description="replace_text：替换成的文字")
    indices: list[int] = Field(
        default_factory=list, description="delete_slides：要删除的页（0 起）"
    )
    order: list[int] = Field(
        default_factory=list, description="reorder：新页序，必须是 0..n-1 的排列"
    )
    color: str | None = Field(default=None, description="set_accent：6 位 hex，如 1D4ED8")
    index: int | None = Field(default=None, description="set_notes：第几页")
    text: str | None = Field(default=None, max_length=2000, description="set_notes：备注内容")


class PptReviseReport(BaseModel):
    """修改执行报告：逐条告诉用户「改了什么、命中几处」。"""

    operations: list[dict] = Field(default_factory=list)
    slide_count: int = Field(..., description="修改后的页数")


class PptSlideInfo(BaseModel):
    index: int
    title: str
    has_image: bool
    has_notes: bool
    text_chars: int


class PptInspectResult(BaseModel):
    """PPT 结构预览。改之前先让用户看到里面有什么。"""

    slide_count: int
    slides: list[PptSlideInfo]
