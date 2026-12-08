"""回复信（Response Letter）生成（B5-35，2026-12-08）。

## 这个模块**不调模型**

回复信的内容全部来自用户自己写的 `response` 字段。这里只做三件事：

1. 按审稿人分组、按编号排序；
2. 把「意见 / 回复」排成对照表（期刊要求的格式）；
3. 导出 docx。

## 为什么不调模型润色

返修信里最致命的是**编造事实**：「我们已补充了 20 组对比实验」——
如果实际只补了 5 组，审稿人核对时立刻失去信任。

模型的「润色」天然倾向于把话说满（「充分证明了」「显著改善」），
而审稿人读的就是这些词。这条链路上，模型能带来的收益（句子更顺）
远小于风险（编出一个不存在的实验）。

所以：**用户写什么就印什么，没写就留空并标注「待补充」。**

## 没写回复怎么办

不是跳过、不是留空白 —— 生成一个显式的 `（待补充）` 占位。

跳过会让用户以为「都写完了」，导出后直接提交，而漏了一整条意见；
占位则在他检查时一眼看到红字。
"""

from __future__ import annotations

import io
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.submission import (
    ReviewCommentStatus,
    SubmissionRecord,
    SubmissionReviewComment,
)
from app.models.user import User

logger = logging.getLogger(__name__)

#: 未写回复时的占位。**必须显眼**：用户导出后是逐条扫一遍确认的。
PENDING_MARK = "（待补充：这条意见还没有写回复）"


def _get_owned(db: Session, user: User, submission_id: uuid.UUID) -> SubmissionRecord:
    record = db.get(SubmissionRecord, submission_id)
    if record is None or (record.owner_id != user.id and user.role != "admin"):
        raise ApiError(404, "SUBMISSION_NOT_FOUND", "投稿记录不存在或不属于你")
    return record


def collect(
    db: Session, *, user: User, submission_id: uuid.UUID
) -> tuple[SubmissionRecord, list[SubmissionReviewComment]]:
    """取投稿记录与它的全部意见。"""
    record = _get_owned(db, user, submission_id)
    comments = list(
        db.scalars(
            select(SubmissionReviewComment)
            .where(SubmissionReviewComment.submission_id == submission_id)
            .order_by(
                SubmissionReviewComment.reviewer.is_(None),
                SubmissionReviewComment.reviewer,
                SubmissionReviewComment.no,
            )
        ).all()
    )
    return record, comments


def summary_line(comments: list[SubmissionReviewComment]) -> str:
    """一句话统计（放在信的开头，也用作导出前的提示）。"""
    total = len(comments)
    if total == 0:
        return "还没有导入审稿意见"
    addressed = sum(1 for c in comments if c.status == ReviewCommentStatus.addressed.value)
    declined = sum(1 for c in comments if c.status == ReviewCommentStatus.declined.value)
    pending = total - addressed - declined
    parts = [f"共 {total} 条"]
    if addressed:
        parts.append(f"已修改 {addressed}")
    if declined:
        parts.append(f"不修改（有理由）{declined}")
    if pending:
        parts.append(f"待处理 {pending}")
    return "，".join(parts)


def build_docx(
    db: Session,
    *,
    user: User,
    submission_id: uuid.UUID,
    salutation: str | None = None,
    closing: str | None = None,
    include_pending: bool = True,
) -> tuple[bytes, str, list[str]]:
    """生成回复信 .docx，返回 (字节流, 文件名, 提示列表)。

    ## 结构

        标题（Response to Reviewers）
        稿件信息（标题 / 期刊）
        致谢段
        ── 逐条对照 ──
        Reviewer 1
          意见 1 / 回复 1
          意见 2 / 回复 2
        Reviewer 2
          ...
        结尾段

    ## `include_pending`

    `False` 时**只导出已写回复的条目**（用于「先给导师看已完成的」）。
    但那会让条目编号不连续 —— 所以文件名与提示里都会说明「只含已回复的 N 条」，
    避免用户误以为这是完整版。
    """
    try:
        from docx import Document
        from docx.shared import RGBColor
    except ImportError as exc:  # pragma: no cover - 依赖已声明
        raise ApiError(
            503,
            "DOCX_NOT_INSTALLED",
            "导出回复信需要 python-docx",
            {"how_to_fix": 'pip install "python-docx>=1.1,<2.0"'},
        ) from exc

    record, comments = collect(db, user=user, submission_id=submission_id)
    if not comments:
        raise ApiError(
            400,
            "NO_COMMENTS",
            "这次投稿还没有审稿意见。先导入意见，再生成回复信",
        )

    if include_pending:
        selected = comments
    else:
        selected = [
            c for c in comments
            if (c.response or "").strip()
            or c.status != ReviewCommentStatus.open.value
        ]
        if not selected:
            raise ApiError(
                400,
                "NO_RESPONSES",
                "还没有写任何回复。至少写一条再导出「只含已回复」的版本",
            )

    warnings: list[str] = []
    pending_count = sum(
        1 for c in comments
        if not (c.response or "").strip() and c.status == ReviewCommentStatus.open.value
    )
    if include_pending and pending_count:
        warnings.append(
            f"有 {pending_count} 条意见还没写回复，信里已用「{PENDING_MARK}」标出"
        )
    if not include_pending:
        warnings.append(
            f"这份只包含已回复的 {len(selected)} 条（共 {len(comments)} 条），"
            "不是完整版"
        )

    document = Document()

    # ---- 标题 ----
    heading = document.add_heading("Response to Reviewers", level=0)
    heading.alignment = 0

    # ---- 稿件信息 ----
    meta = document.add_paragraph()
    run = meta.add_run(f"稿件：{record.paper_title}")
    run.bold = True
    meta.add_run(f"\n期刊 / 会议：{record.venue}")
    if record.status_raw:
        meta.add_run(f"\n审稿系统状态：{record.status_raw}")

    document.add_paragraph()

    # ---- 致谢 ----
    thanks = document.add_paragraph()
    thanks.add_run(
        salutation
        or "感谢各位审稿专家的意见。我们已逐条修改，具体回应如下。"
    )

    document.add_paragraph()

    # ---- 逐条对照 ----
    current_reviewer: int | None | object = object()   # 哨兵：区分「还没开始」与「无审稿人」
    for item in selected:
        if item.reviewer != current_reviewer:
            current_reviewer = item.reviewer
            label = (
                f"Reviewer {item.reviewer}"
                if item.reviewer is not None
                else "审稿意见"
            )
            document.add_heading(label, level=1)

        # 意见
        comment_para = document.add_paragraph()
        c_run = comment_para.add_run(f"意见 {item.no}：")
        c_run.bold = True
        comment_para.add_run(item.comment)

        # 回复
        response_para = document.add_paragraph()
        r_run = response_para.add_run("回复：")
        r_run.bold = True

        response_text = (item.response or "").strip()
        if response_text:
            response_para.add_run(response_text)
        elif item.status == ReviewCommentStatus.declined.value:
            # 标了「不修改」但没写理由 —— 这在回复信里是不能接受的：
            # 审稿人看到「回复：」后面一片空白会认为作者在敷衍
            response_para.add_run(
                "（这条标记为「不修改」，但还没有写理由。"
                "回复信里删掉「不修改」却不给理由是失礼的，请补充说明）"
            )
            warnings.append(
                f"第 {item.no} 条标了「不修改」但没写理由，请补充"
            )
        else:
            pending = response_para.add_run(PENDING_MARK)
            pending.font.color.rgb = RGBColor(0xB4, 0x23, 0x18)

        document.add_paragraph()

    # ---- 结尾 ----
    closing_para = document.add_paragraph()
    closing_para.add_run(
        closing or "再次感谢审稿专家的建议，以上修改请审阅。"
    )

    buffer = io.BytesIO()
    document.save(buffer)
    buffer.seek(0)

    safe = "".join(
        ch for ch in (record.paper_title or "回复信") if ch not in '\\/:*?"<>|'
    ).strip()
    suffix = "" if include_pending else "_部分"
    filename = f"{safe}_回复信{suffix}.docx"

    logger.info(
        "生成回复信：投稿 %s，%d 条（含待补充 %d）",
        submission_id,
        len(selected),
        pending_count,
    )
    return buffer.getvalue(), filename, warnings
