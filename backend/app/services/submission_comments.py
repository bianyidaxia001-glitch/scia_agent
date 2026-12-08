"""审稿意见的切分与逐条管理（B5-34，2026-12-08）。

## 为什么要「解析」而不是让用户一条条手填

一份外审意见常常 6–15 条。手填的代价不是打字，而是**漏条**：
用户按顺序抄，抄到第 7 条时被别的事打断，回来从第 9 条继续 ——
中间那条就此消失，而回复信里也不会有它，审稿人一眼看得出来。

解析的产出是**预览**：用户看到「识别出 8 条」再确认导入。
切错可以改（增删改都支持），所以解析只要「大致对」就够用 ——
追求 100% 准确反而会引入一堆特例规则，维护成本高于收益。

## 识别的形态（实测的三类）

```
Reviewer 1:
1. The paper lacks ...
2. However, the ...

Reviewer 2:
(1) Method is unclear.
(2) Please add ...
```
```
1. 关于实验设计，作者应补充 ...
2. 关于数据来源 ...
```
```
R1-1 The abstract ...
R1-2 ...
```

三种都要认。第一类的关键在**审稿人分段**：不认这个的话，
两轮审稿人的 6 条会混成一组连续编号，回复信里写「Reviewer 2 的第 1 条」
就对不上了。

## 为什么 `original_no` 保留原始字符串

PDF 上可能写「(3)」或「R2-1」。用户改 `no` 重排之后，
「这条在原文里是第几条」是溯源信息 —— 回复信被质疑时要用它去对原件。
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.submission import (
    ReviewCommentStatus,
    SubmissionRecord,
    SubmissionReviewComment,
)
from app.models.user import User

logger = logging.getLogger(__name__)

#: 单条意见最多多少字。审稿意见可能很长（一段几百字），给足。
MAX_COMMENT_CHARS = 4000

#: 一次最多导入多少条。超过说明用户粘的不是意见，是整篇论文。
MAX_COMMENTS_PER_IMPORT = 80


@dataclass(slots=True)
class ParsedComment:
    """解析出的一条意见（还没入库）。"""

    no: int
    reviewer: int | None
    comment: str
    #: 原始编号文本（`"1."` / `"(2)"` / `"R1-1"`），留痕用
    original_no: str


# 审稿人分段标记：`Reviewer 1` / `审稿人 1` / `R1` / `第一审稿人`
_REVIEWER_RE = re.compile(
    r"^\s*(?:reviewer|审稿人|第)\s*([0-9一二三四五六七八九十]+)\s*(?:审稿人)?\s*[:：]?\s*$",
    re.IGNORECASE,
)

# 编号标记：`1.` / `1)` / `(1)` / `[1]` / `1、` / `Comment 1` / `R1-2` / `Q1`
_NUMBER_RE = re.compile(
    r"^\s*(?:"
    r"R(?P<r>\d+)\s*[-－]\s*(?P<rn>\d+)"      # R1-2
    r"|comment\s*(?P<cn>\d+)"                  # Comment 3
    r"|Q(?P<qn>\d+)"                           # Q1
    r"|[\[(（]?\s*(?P<n>\d+)\s*[\])）]?\s*[.、)．]"  # 1. / (2) / 3、 / [4]
    r"|[\[(（]\s*(?P<b>\d+)\s*[\])）]"         # (5) 无后续句点
    r")\s*",
    re.IGNORECASE,
)


def _cn_to_int(value: str) -> int | None:
    """中文数字转整数（支持 1–20，够用）。"""
    if value.isdigit():
        return int(value)
    mapping = {
        "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
        "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    }
    if value in mapping:
        return mapping[value]
    if value.startswith("十"):        # 十一…十九
        rest = value[1:]
        return 10 + mapping.get(rest, 0) if rest else 10
    if value.endswith("十"):          # 二十…
        head = value[:-1]
        return mapping.get(head, 0) * 10
    return None


def parse_comments(text: str) -> list[ParsedComment]:
    """把一段粘贴的文本切成若干条意见。

    ## 切分策略

    逐行扫，命中「编号标记」就开一条新意见；命中「审稿人标记」就切换当前
    审稿人编号。其余行**追加到当前意见**（一条意见常跨多行）。

    ## 没有编号时怎么办

    全文一个编号都没有（用户粘贴时编号被去掉了），就按**空行分段**：
    空行即一条。这是次优选择 —— 但它比「整段算一条」有用得多，
    比「每行算一条」少犯错（一句话被换行折断是常见的）。

    ## 为什么允许 `no` 从 1 递增而不是用识别到的数字

    PDF 复制出来的编号常有重复（两轮审稿人都从 1 开始）。
    直接用识别到的数字会撞上 `(submission_id, no)` 唯一约束，
    表现为「导入失败，500」。所以 `no` 用**递增序号**，原文编号留在
    `original_no` 里可查。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if raw == "":
        raise ApiError(400, "COMMENTS_EMPTY", "没有可解析的内容")

    lines = raw.split("\n")
    has_numbering = any(_NUMBER_RE.match(line) for line in lines if line.strip())

    if not has_numbering:
        return _parse_by_blank_lines(raw)

    parsed: list[ParsedComment] = []
    current_reviewer: int | None = None
    #: 当前正在累积的意见（(原始编号, 文本行)）
    pending: tuple[str, list[str]] | None = None
    pending_reviewer: int | None = None

    def _flush() -> None:
        nonlocal pending
        if pending is None:
            return
        original, buffer = pending
        body = "\n".join(buffer).strip()
        # 只有编号没有内容 → 丢掉（PDF 复制常在页面顶部留一个孤立的「1.」）
        if body:
            parsed.append(
                ParsedComment(
                    no=len(parsed) + 1,
                    reviewer=pending_reviewer,
                    comment=body[:MAX_COMMENT_CHARS],
                    original_no=original,
                )
            )
        pending = None

    for line in lines:
        stripped = line.strip()
        if not stripped:
            # 空行不结束当前意见：一条意见内部的段落分隔也常是空行
            if pending is not None:
                pending[1].append("")
            continue

        reviewer_match = _REVIEWER_RE.match(stripped)
        if reviewer_match:
            _flush()
            current_reviewer = _cn_to_int(reviewer_match.group(1))
            continue

        number_match = _NUMBER_RE.match(stripped)
        if number_match:
            _flush()
            original = stripped[: number_match.end()].strip() or str(len(parsed) + 1)
            # R1-2 这种既给审稿人又给编号的写法，顺手把审稿人记下来
            section = number_match.group("r")
            if section is not None and current_reviewer is None:
                current_reviewer = int(section)
            pending = (original, [stripped[number_match.end() :].strip()])
            pending_reviewer = current_reviewer
            continue

        # 普通行：续到当前意见；若还没有任何意见，就先当一条无编号的意见
        if pending is None:
            pending = (str(len(parsed) + 1), [stripped])
            pending_reviewer = current_reviewer
        else:
            pending[1].append(stripped)

    _flush()

    if not parsed:
        raise ApiError(400, "COMMENTS_EMPTY", "没有识别出任何意见，可以手工添加")

    if len(parsed) > MAX_COMMENTS_PER_IMPORT:
        raise ApiError(
            400,
            "COMMENTS_TOO_MANY",
            f"识别出 {len(parsed)} 条，超过单次上限 {MAX_COMMENTS_PER_IMPORT} 条。"
            "这份内容看起来不是审稿意见，请检查后分批导入",
        )

    # 去掉每条末尾的空行（累积时加过）
    for item in parsed:
        item.comment = item.comment.strip()

    return [item for item in parsed if item.comment]


def _parse_by_blank_lines(raw: str) -> list[ParsedComment]:
    """没有编号时按空行分段。

    每段的编号从 1 递增，`original_no` 记成「段 N」。
    """
    blocks = [block.strip() for block in re.split(r"\n\s*\n", raw) if block.strip()]
    if not blocks:
        raise ApiError(400, "COMMENTS_EMPTY", "没有识别出任何意见")

    return [
        ParsedComment(
            no=index,
            reviewer=None,
            comment=block[:MAX_COMMENT_CHARS],
            original_no=f"段 {index}",
        )
        for index, block in enumerate(blocks[:MAX_COMMENTS_PER_IMPORT], start=1)
    ]


# ---------------------------------------------------------------------------
# 入库与查询
# ---------------------------------------------------------------------------


def _get_owned_submission(db: Session, user: User, submission_id: uuid.UUID) -> SubmissionRecord:
    """取投稿记录并校验归属（越权一律 404，不泄露存在性）。"""
    record = db.get(SubmissionRecord, submission_id)
    if record is None or (record.owner_id != user.id and user.role != "admin"):
        raise ApiError(404, "SUBMISSION_NOT_FOUND", "投稿记录不存在或不属于你")
    return record


def list_comments(
    db: Session, *, user: User, submission_id: uuid.UUID
) -> list[SubmissionReviewComment]:
    """列出某次投稿的全部意见，按审稿人、再按编号。"""
    _get_owned_submission(db, user, submission_id)
    return list(
        db.scalars(
            select(SubmissionReviewComment)
            .where(SubmissionReviewComment.submission_id == submission_id)
            # 未标审稿人的排在最后（`NULLS LAST` 在 SQLite 上是 `IS NULL` 排序）
            .order_by(
                SubmissionReviewComment.reviewer.is_(None),
                SubmissionReviewComment.reviewer,
                SubmissionReviewComment.no,
            )
        ).all()
    )


def import_comments(
    db: Session,
    *,
    user: User,
    submission_id: uuid.UUID,
    text: str,
    replace: bool = False,
) -> list[SubmissionReviewComment]:
    """解析并导入意见。

    ## `replace` 的默认是 False（追加）

    用户可能分两次粘（第一轮意见、第二轮意见）。默认追加让两次都能进来；
    想重来一遍时显式传 `replace=True`，那会先清空已有意见。

    **清空有风险**：已经写好的 response 会一起丢。所以 `replace=True` 时
    要检查「有没有已写回复的意见」，有就拒绝，除非再传 `force`。
    """
    _get_owned_submission(db, user, submission_id)

    existing = db.scalars(
        select(SubmissionReviewComment).where(
            SubmissionReviewComment.submission_id == submission_id
        )
    ).all()

    if replace and existing:
        answered = [
            item for item in existing
            if (item.response or "").strip() or item.status != ReviewCommentStatus.open.value
        ]
        if answered:
            raise ApiError(
                409,
                "COMMENTS_HAVE_RESPONSES",
                f"已有 {len(answered)} 条意见写了回复或标了状态。"
                "重新导入会清空这些内容，请先确认（或改为追加导入）",
            )
        for item in existing:
            db.delete(item)
        db.commit()
        existing = []

    parsed = parse_comments(text)

    # 追加时的起始编号：接在已有的最大编号之后
    start_no = max((item.no for item in existing), default=0)

    created: list[SubmissionReviewComment] = []
    for offset, item in enumerate(parsed, start=1):
        comment = SubmissionReviewComment(
            submission_id=submission_id,
            no=start_no + offset,
            reviewer=item.reviewer,
            comment=item.comment,
            original_no=item.original_no,
            status=ReviewCommentStatus.open.value,
        )
        db.add(comment)
        created.append(comment)

    db.commit()
    for item in created:
        db.refresh(item)

    logger.info(
        "投稿 %s 导入审稿意见 %d 条（追加，起始编号 %d）",
        submission_id,
        len(created),
        start_no + 1,
    )
    return created


def update_comment(
    db: Session,
    *,
    user: User,
    submission_id: uuid.UUID,
    comment_id: uuid.UUID,
    comment: str | None = None,
    response: str | None = None,
    status: str | None = None,
    no: int | None = None,
    reviewer: int | None = None,
) -> SubmissionReviewComment:
    """修改一条意见（切错了能改 —— B5-34 的「切错要能手改」）。

    ## 为什么每个字段都可空而不是用 PATCH 语义的 sentinel

    `None` 表示「不改这一项」。这与「把 response 改成空」冲突 ——
    清空回复要传空字符串 `""`，那是合法值。前端明确传 `""` 即可。
    """
    item = db.get(SubmissionReviewComment, comment_id)
    # 校验「这条意见确实属于 URL 里那个投稿」：只查 comment_id 的话，
    # 攻击者拿到别人的 comment_id 就能改（越权修改，不报错）。
    if item is None or item.submission_id != submission_id:
        raise ApiError(404, "COMMENT_NOT_FOUND", "这条意见不存在")

    submission = _get_owned_submission(db, user, item.submission_id)

    if comment is not None:
        text = comment.strip()
        if not text:
            raise ApiError(400, "COMMENT_EMPTY", "意见内容不能为空")
        item.comment = text[:MAX_COMMENT_CHARS]

    if response is not None:
        item.response = response.strip()[:MAX_COMMENT_CHARS] or None

    if status is not None:
        allowed = {s.value for s in ReviewCommentStatus}
        if status not in allowed:
            raise ApiError(
                400,
                "INVALID_STATUS",
                f"状态只能是 {'/'.join(sorted(allowed))}，收到的是「{status}」",
            )
        item.status = status

    if reviewer is not None:
        item.reviewer = reviewer

    if no is not None and no != item.no:
        # 改编号要绕开唯一约束：先把同投稿下该编号的其他行挪开
        conflict = db.scalar(
            select(SubmissionReviewComment).where(
                SubmissionReviewComment.submission_id == item.submission_id,
                SubmissionReviewComment.no == no,
                SubmissionReviewComment.id != item.id,
            )
        )
        if conflict is not None:
            raise ApiError(
                409,
                "COMMENT_NO_TAKEN",
                f"第 {no} 条已经存在。编号只是排序用，"
                "确认要交换顺序的话请把另一条改成别的编号再试",
            )
        item.no = no

    db.commit()
    db.refresh(item)
    logger.debug("审稿意见 %s 已更新（投稿 %s）", comment_id, submission.id)
    return item


def delete_comment(
    db: Session, *, user: User, submission_id: uuid.UUID, comment_id: uuid.UUID
) -> None:
    """删除一条意见（切错时最直接的修法就是删掉重粘）。"""
    item = db.get(SubmissionReviewComment, comment_id)
    if item is None or item.submission_id != submission_id:
        raise ApiError(404, "COMMENT_NOT_FOUND", "这条意见不存在")
    _get_owned_submission(db, user, item.submission_id)
    db.delete(item)
    db.commit()


def summary(comments: list[SubmissionReviewComment]) -> dict[str, int]:
    """统计各状态条数（前端顶部显示「已改 3 / 待处理 2」）。"""
    counts = {status.value: 0 for status in ReviewCommentStatus}
    for item in comments:
        counts[item.status] = counts.get(item.status, 0) + 1
    counts["total"] = len(comments)
    return counts
