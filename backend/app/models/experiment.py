"""实验记录模型（菜单 #6「实验对比辅助」左栏数据源）。

## 为什么单独一张表而不是复用 `experiment_plans`

`experiment_plans`（0010 迁移）存的是**从文献里抽出来的实验方案**——它是「别人怎么做的」，
只读、由抽取流程写入，不可编辑。
本表存的是「**我自己做的实验**」——可新增、可编辑、会持续迭代，还要挂自己的图表和结论。
两者语义完全不同：一个是知识输入，一个是工作产出。混在一起会让「文献里的数据被误改成我的数据」。

## 为什么要存 metrics 快照

对比页的核心是「同一指标，我的值 vs 文献的值」。指标名在抽取阶段是自由文本
（抗拉强度 / tensile strength / UTS 都指同一件事），如果只存原始字符串，每次对比都要重做一轮
归一化，而且归一化规则一变，历史对比结果就跟着变。
因此这里同时存：
- `metrics`：原始录入值，保留用户原样输入
- `metrics_key`：归一化后的检索键，供对比页做等值匹配

## 图表为什么不存图

`figure_refs` 只存文件引用（key + 说明），图片本体落在 `backend/storage/`。
把二进制塞进数据库会让备份变慢、Alembic 迁移变重，且 SQLite 单文件超过几百 MB 后读写都明显退化。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.session import Base
from app.models.user import utcnow


class ExperimentRecordStatus(str, Enum):
    """实验记录的进展状态。

    用字符串存（而非数据库枚举），后续加状态不需要改列类型。
    """

    planning = "planning"  # 计划中，还没开始做
    running = "running"  # 进行中
    finished = "finished"  # 已完成，数据齐全
    failed = "failed"  # 失败或作废，但保留记录


class ExperimentRecord(Base):
    """一条「我的实验」记录。"""

    __tablename__ = "experiment_records"
    __table_args__ = (
        # 主查询是「某个人的全部实验，按时间倒序」
        Index("ix_experiment_records_owner_created", "owner_id", "created_at"),
        # 对比页会按状态筛「已完成的」
        Index("ix_experiment_records_owner_status", "owner_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    #: 所属研究方向（可空 = 未分类）。B2-9（2026-12-04）
    #:
    #: 与 `Document.project_id` 同一口径：**数据库层不建约束**（SQLite 加约束
    #: 需重建表，且默认不强制），删方向时由 `project_service.delete_project`
    #: 在应用层置空 —— 写在应用层才能被测试守住，换库行为也一致。
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("research_projects.id"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(300), nullable=False)
    # 关联的选题方案（可空：允许先做实验后补选题关联）
    topic_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("topic_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ExperimentRecordStatus.planning.value, index=True
    )

    # 实验条件：材料 / 设备 / 工艺参数等，自由结构，不预设字段
    conditions: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # 原始指标值：[{"name": "抗拉强度", "value": 420, "unit": "MPa"}, ...]
    metrics: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    # 归一化检索键：{"抗拉强度": 420, "延伸率": 12.5}，供对比页做等值匹配
    metrics_key: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    # 图表文件引用：[{"key": "storage/fig/xx.png", "caption": "应力-应变曲线"}]
    figure_refs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    #: 执行步骤（B5-19）：`[{"id", "text", "done", "done_at", "note"}]`
    #:
    #: 由「实验方案」一键转出（`POST /{id}/steps:from-plan`），也可以手动增删。
    #: **`done_at` 只能由服务端写** —— 前端时钟不可信，改系统时间或时区错配
    #: 都会把一个假时间写进「我什么时候做的实验」。
    #:
    #: 步骤是**一次性快照**：方案后来改了，不回写已做过的实验，
    #: 否则历史记录会跟着变，而人记不住当初到底按什么做的。
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

    #: 结构化区块（B5-20）：`[{"id", "tab", "title", "type", "content"}]`
    #:
    #: 四个分页（overview / process / results / files）各放若干区块，
    #: 类型 `text` / `table` 自带内容，`metrics` / `files` 只是渲染记录自身的
    #: `metrics` / `figure_refs`（**不存副本**，否则出现两个真相）。
    #: 归一化在 `services/experiment_sections.normalize_sections`。
    sections: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    #: 修改留痕（B5-22）：`[{"at", "by_id", "by_name", "fields", "summary"}]`
    #:
    #: **只记字段名和摘要，不存快照** —— 见 `services/experiment_revision`
    #: 模块开头的说明（快照会长到几百 KB，并引出「恢复到第 N 版」这种需求）。
    #: 上限 50 条，早于它的改动被裁掉。
    revisions: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<ExperimentRecord {self.title!r} status={self.status}>"
