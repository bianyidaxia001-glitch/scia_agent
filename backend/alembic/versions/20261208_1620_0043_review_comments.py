"""投稿的审稿意见逐条（B5-34）。

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-08

## 为什么独立一张表

审稿意见不是「一段文本」而是**一组可逐条回应的条目**。真实使用中：

- 每条意见要单独回复（response letter 必须一一对应）；
- 每条状态不同（已改 / 不打算改但有理由 / 待讨论）；
- 审稿人编号要保留（Reviewer 1 的 3 条不能与 Reviewer 2 的混成 6 条）。

塞进 `submission_records.notes` 一个文本字段里，上面三件事都做不到 ——
而「逐条回应」正是返修的核心工作。

## 为什么 `no` 不是自增主键

`no` 是**审稿系统里的编号**（用户看到的那份 PDF 上的 1/2/3），
用于回复信里写「针对第 3 条意见」。它由用户或解析器给，可能与插入顺序不同：
用户手工加一条「补充意见」放在最前，编号仍是 0 或手动指定。

用自增主键当 `no` 会让「重排意见顺序」变成改主键 —— 那是不该动的。

唯一约束放在 `(submission_id, no)`：同一次投稿下编号不重复，
但不同投稿各自从 1 开始。

## 为什么 `status` 是三值而不是布尔

`open`（待处理）/ `addressed`（已改）/ `declined`（不改，有理由）。
「不改」是**正当结果**（审稿人可能误解了方法），不是「未完成」。
用布尔 `done` 会把「明确拒绝并说明理由」和「还没做」混成一个状态 ——
回复信里这两种措辞完全不同。

## 为什么 `original_no` 也要存

解析器识别出的原始编号。用户可能改 `no`（重新排序），
但「这份意见在 PDF 上是第几条」是溯源信息，改了就找不回去了。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "submission_review_comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("no", sa.Integer(), nullable=False),
        #: 审稿人序号（1 / 2 / 3）。可空：有些期刊的意见不标审稿人。
        sa.Column("reviewer", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=False),
        #: 我的回复。空表示还没写。
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        #: 解析器识别出的原始编号（改 `no` 后仍能溯源）
        sa.Column("original_no", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["submission_id"], ["submission_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )

    # 主查询：某次投稿的全部意见，按审稿人、再按编号
    op.create_index(
        "ix_submission_review_comments_sub",
        "submission_review_comments",
        ["submission_id", "reviewer", "no"],
    )

    # 同一次投稿下编号唯一（不同投稿各自从 1 开始，所以约束带 submission_id）
    op.create_index(
        "uq_submission_review_comments_no",
        "submission_review_comments",
        ["submission_id", "no"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_submission_review_comments_no", table_name="submission_review_comments")
    op.drop_index("ix_submission_review_comments_sub", table_name="submission_review_comments")
    op.drop_table("submission_review_comments")
