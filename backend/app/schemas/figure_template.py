"""图样式模板的请求 / 响应模型（D2）。

## 校验为什么这么细

前端 `utils/figureStyle.ts` 已经有一套逐字段钳值（`parseStyle`），这里**再做一遍**
不是重复劳动，两处防的东西不同：

- 前端钳的是「从存储读出来的值」—— 防**旧版本前端存的坏数据**；
- 后端钳的是「请求里的值」—— 防**绕过前端直接调接口**（curl / 脚本）。

真实会遇到的场景：用户 A 在旧版前端存了 `titleSize: 60`，那个版本的滑块上限是 60；
后来上限收到 28，用户 B 在新版里点了「套用」—— 若不在这里钳，
ECharts 会把标题画成 60px 并撑破画布，而界面上滑块停在 28。

`ge` / `le` 的边界必须与 `frontend/src/utils/figureStyle.ts` 的 `RANGES`
逐字一致。不一致的后果是「同一个模板在两端算出不同的图」，很难查。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FigureStylePayload(BaseModel):
    """12 个样式字段。范围与前端 `RANGES` 一致。"""

    #: 标题字号。滑块 12–28
    title_size: int = Field(ge=12, le=28)
    #: 轴标签字号。滑块 9–18
    axis_font_size: int = Field(ge=9, le=18)
    #: 配色方案下标（`THEMES` 的顺序即下标）。当前 5 套。
    #:
    #: ⚠️ **加配色主题时必须同步改这里的 `le`**。写死上限是权衡：
    #: 不写的话前端传 99 会被静默钳成第 0 套（用户看到「我套用了模板但配色不对」），
    #: 而 422 会明确报「这个配色不存在」—— 后者可查。
    palette_index: int = Field(ge=0, le=4)
    legend_pos: Literal["top", "bottom", "right", "none"]
    #: 数值标签（柱顶显示数值）
    show_label: bool
    show_grid_x: bool
    show_grid_y: bool
    #: 柱宽（px）。滑块 6–48
    bar_width: int = Field(ge=6, le=48)
    #: 线宽（px）。滑块 1–6
    line_width: int = Field(ge=1, le=6)
    #: 折线平滑
    smooth: bool
    #: 面积渐变
    area: bool
    ratio: Literal["16:9", "4:3", "1:1", "3:4"]


class FigureTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    style: FigureStylePayload


class FigureTemplateUpdate(BaseModel):
    """改名 / 改样式，两项都可选（只传一项就只改一项）。"""

    name: str | None = Field(default=None, min_length=1, max_length=40)
    style: FigureStylePayload | None = None


class FigureTemplatePublic(BaseModel):
    """一条模板。

    `id` 是字符串（前端 `CustomStyle.id` 就是 string，沿用同一形状 ——
    这样「本地样式」与「服务端模板」在 `FigureStylePanel` 里能走同一套渲染）。
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    style: FigureStylePayload
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row) -> "FigureTemplatePublic":
        """从 ORM 行转出来。

        JSON 列里的 key 是 **snake_case**（后端命名），前端 `FigureStyle` 是
        camelCase。转换放在这里而不是让前端做 —— 前端做的话，
        「哪些字段要转」这件事会散在 api 层与组件层两处。

        **缺字段时用默认值**，不抛错：老模板可能是在字段更少的时候存的。
        """
        style = row.style or {}
        return cls(
            id=row.id,
            name=row.name,
            style=FigureStylePayload(
                title_size=style.get("title_size", 16),
                axis_font_size=style.get("axis_font_size", 12),
                palette_index=style.get("palette_index", 0),
                legend_pos=style.get("legend_pos", "top"),
                show_label=style.get("show_label", False),
                show_grid_x=style.get("show_grid_x", False),
                show_grid_y=style.get("show_grid_y", True),
                bar_width=style.get("bar_width", 20),
                line_width=style.get("line_width", 2),
                smooth=style.get("smooth", False),
                area=style.get("area", False),
                ratio=style.get("ratio", "16:9"),
            ),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
