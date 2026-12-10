"""我的图库（B5-30）。

## 为什么要有这张表

在此之前，绘图页产出的图**只存在于两个地方**：用户点「导出 PNG」下载到本地，
或者留在浏览器 localStorage 的草稿里。后果：

- 想用同一张图做 PPT（B5-27 真嵌图）和成果页，得重新导一次、再手动找文件；
- 换台电脑、清缓存，图就没了；
- 拼图（B5-14）要把几张图放在一起，只能靠「当前会话里的 store」，
  跨会话就散。

所以需要服务端存一份：**图是研究过程的产物，不是临时文件**。

## 为什么「只增不删」，不做自动 GC

计划表明确写了这条，理由值得记下来：**引用计数没做对会删掉在用的图**。

具体风险：一张图可能同时被三处引用 —— PPT 里的某一页、成果页的「主要图表」、
某个实验记录的回传图。如果图库按「最近 N 天没访问就清」或「被引用数为 0 就删」，
一旦计数算错（比如 PPT 只在导出时读一次，平时引用数是 0），
用户三个月后打开旧 PPT 重导，图就没了 —— 而那时他早就想不起原图长什么样。

**这张表只做「手动管理」**：用户自己点删除才删。代价是可能攒一堆废图，
但那比「悄悄删掉还要用的图」好得多。

## 为什么 `file_key` 而不是把 PNG 存进 BLOB

一张 300dpi 双栏图约 300KB–1.5MB。存进 SQLite 的 BLOB 会让：

- 每次 `SELECT *`（哪怕是列表页只要标题）都把图读进内存；
- 演示库从 13MB 涨到几十 MB，且每次改动都产生新 blob（见 `.gitignore` 的注释）。

放 `storage/`（`save_stream`）则列表页只读元数据，取图走单独的下载接口。

## 为什么记 `width` / `height` / `dpi`

图库里要显示缩略图、要告诉用户「这张是单栏还是双栏」。这三个字段在
**上传时由前端报**（`canvas` 知道自己的像素数与设定的 dpi），后端不做解码 ——
解码一张 1.5MB 的 PNG 只为读尺寸，不如让前端顺手带上。
后端只用它做「合理性警告」（比如 0 dpi），不阻断。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.user import utcnow


class FigureSource:
    """图从哪来。

    与 `ChartKind`（图型）不是一回事：这里说的是**产出的入口**。
    """

    #: 数据图表页单张导出（柱/线/散点/森林图…）
    chart = "chart"
    #: 拼图页合成的多图合一（B5-14）
    composite = "composite"
    #: 本地图片上传（老图、别人给的图）
    upload = "upload"
    #: 实验记录一键出图（D1）。与 `chart` 的区别：这张图**有数据来源**，
    #: 数据变了能判断出来，也能回到那批数据重出一次。
    experiment = "experiment"


class LibraryFigure(Base):
    """图库里的一件成品图。"""

    __tablename__ = "library_figures"
    __table_args__ = (
        # 主查询：我的图，按时间倒序。带 owner 是因为多用户共用一套库
        Index("ix_library_figures_owner_created", "owner_id", "created_at"),
        # 「这张图属于哪篇论文 / 哪个课题」的筛选（可为空，空表示不属于任何）
        Index("ix_library_figures_project", "project_id"),
        # 「这条实验出过哪些图」（D1 重算入口的主查询）
        Index("ix_library_figures_source", "source_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )

    #: 展示名。用户可改（重命名），默认取图表标题
    title: Mapped[str] = mapped_column(String(200), nullable=False)

    #: 来源入口，见 `FigureSource`
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default=FigureSource.chart
    )

    #: 来源对象的 id（D1：`source == "experiment"` 时是实验记录 id）。
    #:
    #: **故意不加外键**。图库的既有边界是「图只在用户手点时删」，
    #: 加了 CASCADE 会让「删实验记录」顺带删掉已经插进论文的那张图；
    #: SET NULL 在 SQLite 的 batch 迁移里行为不一致。只存 id：
    #: 读不到来源记录时不报错，只是不显示「重算」入口 ——
    #: 「来源没了但图还在」是正确状态。
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    #: 出图参数与数据快照（D1）。`upload` / `chart` / `composite` 为 NULL。
    #:
    #: 结构见 `services/experiment_chart.build_chart_data`。存 `series` 快照
    #: 是为了判断「数据已变」：现算一遍当前数据与它逐点比对。
    #: 不存 hash —— 浮点数场景下 hash 一致但值不同并非理论问题，
    #: 而且 hash 对不上时无法告诉用户「哪几个点变了」。
    chart_spec: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    #: 图型（`bar` / `line` / `coef` …）。拼图与上传为空 —— 它们没有单一图型
    chart_kind: Mapped[str | None] = mapped_column(String(24), nullable=True)

    #: 存储层相对键（`storage.resolve()` 解析成绝对路径）
    file_key: Mapped[str] = mapped_column(String(512), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    #: 像素尺寸与物理分辨率（前端上报，后端不解码）
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 300 / 600 等。0 或空表示未知（上传的老图常见）
    dpi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: 物理宽度（毫米）。按 `width / dpi * 25.4` 算好存着，免得每次列表都算
    width_mm: Mapped[int | None] = mapped_column(Integer, nullable=True)

    #: 归属课题（B2-11 的 project）。空 = 未归类
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    #: 备注（用户自己记「这张是给第三章用的」）
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    #: 改名 / 改备注的时间。`created_at` 是排序依据，这个只用于「最近动过」
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<LibraryFigure {self.title!r} {self.source} {self.width}x{self.height}>"
