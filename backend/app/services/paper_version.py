"""章节版本历史服务（B4-8）。

## 三句话讲清这套东西的边界

1. **`revision` 是乐观锁，这张表是历史。** 两者不混用，理由见
   `models/paper_version.py` 顶部。
2. **快照存「覆盖前」。** 用户要回到的是「刚才那版」，所以每次即将覆盖时先存当前内容。
3. **回滚也算一次编辑。** 回滚前先给当前存一版 —— 回滚本身可能是误操作。

## 什么时候拍快照

| 动作 | 拍不拍 | 为什么 |
|---|---|---|
| 保存正文（`save_section`） | 拍 | 这是最主要的「我改了三遍」场景 |
| 生成覆盖（`generate_section`） | 拍 | 生成会整体替换正文，是破坏性最强的动作 |
| 引用重排（`renumber`） | **不拍** | 它只改 `[n]` 编号，不是作者写的字；拍了会把真正的手改挤出保留窗口 |
| 回滚（`restore`） | 拍（回滚前） | 回滚本身可能是误操作 |

## 保留多少版

`MAX_VERSIONS = 20`。理由与综述那边一致：够回溯一整天的工作，又不至于让
「重写前那版」被几十条自动快照挤掉。按章存，一章 20 版、全文 7 章也就 140 条
记录，每条几 KB —— 单机 SQLite 完全不心疼。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.paper import PaperSection, SectionKind
from app.models.paper_version import PaperSectionVersion
from app.models.user import User
from app.services.rich_text import plain_chars

logger = logging.getLogger(__name__)

#: 每章保留的历史版本数上限
MAX_VERSIONS = 20

#: 合法的快照原因。未知值一律按 `save` 处理 —— 前端按标签表映射，多一个新值
#: 显示成原文也比如白或报错好；但**存库前要收敛**，否则同一类动作会出现两种写法。
REASONS = ("save", "generate", "renumber", "restore")


def _normalize_reason(reason: str | None) -> str:
    text = str(reason or "").strip()
    return text if text in REASONS else "save"


def snapshot(
    db: Session,
    section: PaperSection,
    *,
    reason: str = "save",
    editor: User | None = None,
    commit: bool = False,
) -> PaperSectionVersion:
    """给章节**当前**内容拍一版。

    ## 必须在本函数之后才覆盖 `section.content`

    这是这套东西最容易写反的一处。若先覆盖再调本函数，存下来的是「新版」，
    用户点回滚会回到刚刚那一版，界面上看像「回滚没生效」。

    ## 为什么 `commit` 默认 False

    调用方（`save_section` / `generate_section`）已经把内容改动和快照放在同一次
    事务里，一起提交才原子：不会出现「快照存了、正文没存」或反过来。
    需要独立提交的场景（测试、脚本）显式传 `commit=True`。

    ## 空内容不拍

    新建章节 `content` 是空串。给它拍一版会让时间轴上出现一串「0 字」条目，
    而「从空白变成有内容」不是「改稿」 —— 用户要回滚到的也不会是空白。
    """
    if (section.content or "").strip() == "" and (section.title or "").strip() == "":
        # 全空（连标题都没有）没有任何信息量，跳过
        return PaperSectionVersion(
            section_id=section.id, title="", content="", revision=section.revision
        )

    record = PaperSectionVersion(
        section_id=section.id,
        title=section.title or "",
        content=section.content or "",
        # 对照标签：这一版对应当时的第几版。回滚后这个数字仍保留原值 ——
        # 它记录的是「历史上那一刻」，改写它等于篡改历史
        revision=section.revision,
        reason=_normalize_reason(reason),
        editor_id=editor.id if editor is not None else None,
    )
    db.add(record)
    if commit:
        db.commit()
        db.refresh(record)
    return record


def prune(db: Session, section_id: uuid.UUID) -> int:
    """只留最近 `MAX_VERSIONS` 版，返回删掉的条数。

    ## 为什么在写入后立刻剪，而不是定时清理

    没有后台任务框架，加一个 cron 只为删几张表不值。而写入时就地删是 O(1)
    代价（有索引、删的永远是少数几条），且保证任何时刻表的最大长度可预测 ——
    演示库里不会出现「某个手改三十次的章节把库撑大」这种情况。
    """
    total = db.scalar(
        select(func.count()).select_from(PaperSectionVersion).where(
            PaperSectionVersion.section_id == section_id
        )
    )
    if total is None or total <= MAX_VERSIONS:
        return 0

    # 按 created_at 倒序，取第 MAX_VERSIONS 条之后的所有 id 删掉。
    # 用 `created_at` 而不是 `id`：同一次请求里拍的几条时间戳可能相同，
    # 而 id 是 UUID4，序不确定 —— 按 id 剪会随机丢掉中间某条。
    keep_ids = list(
        db.scalars(
            select(PaperSectionVersion.id)
            .where(PaperSectionVersion.section_id == section_id)
            .order_by(PaperSectionVersion.created_at.desc())
            .limit(MAX_VERSIONS)
        )
    )
    if not keep_ids:
        return 0
    result = db.execute(
        delete(PaperSectionVersion)
        .where(PaperSectionVersion.section_id == section_id)
        .where(PaperSectionVersion.id.not_in(keep_ids))
    )
    return int(result.rowcount or 0)


def list_versions(
    db: Session,
    section: PaperSection,
    *,
    limit: int = 50,
) -> list[PaperSectionVersion]:
    """某章的版本历史，新→旧。

    ## 为什么限制条数而不是分页

    每章上限 20 条（`MAX_VERSIONS`），一页够。加分页只是把「共 20 条」拆成
    「第 1 页 10 条」，用户还得点一次才看得全。`limit` 参数留着是为了
    测试与将来可能的调整，不作为界面分页用。
    """
    safe_limit = max(1, min(int(limit), MAX_VERSIONS * 2))
    return list(
        db.scalars(
            select(PaperSectionVersion)
            .where(PaperSectionVersion.section_id == section.id)
            # created_at 相同（同一秒内）时用 id 兜底，保证序稳定
            .order_by(PaperSectionVersion.created_at.desc(), PaperSectionVersion.id.desc())
            .limit(safe_limit)
        )
    )


def get_owned_version(
    db: Session, section: PaperSection, version_id: uuid.UUID
) -> PaperSectionVersion:
    """取一条版本，且必须属于这一章。

    ## 为什么要校验 `section_id` 而不是只按 id 查

    版本 id 是 UUID，但 UUID 不等于权限。若不校验归属，A 用户拿着别人的版本 id
    能把它读出来（列表接口不会给，但回滚接口会）。这里与
    `get_owned_section` 同一套口径：**先过归属，再谈操作**。
    """
    version = db.get(PaperSectionVersion, version_id)
    if version is None or version.section_id != section.id:
        raise ApiError(404, "VERSION_NOT_FOUND", "这个版本不存在（可能已被清理）")
    return version


def restore(
    db: Session,
    section: PaperSection,
    version: PaperSectionVersion,
    *,
    editor: User | None = None,
) -> PaperSection:
    """把某条历史版本写回章节。

    ## 四件事的顺序不能变

    1. **先给当前内容拍一版**（reason=`restore`）—— 回滚本身可能是误操作，
       不给退路的话，「手滑点错版本」就永久丢了当前稿。
    2. 再写回目标内容与标题。
    3. `revision` **+1**（不是改回旧值）—— 它是乐观锁，只能往前走。
       改回旧值会让别的标签页持有的 `expected_revision` 突然「又对了」，
       于是它拿着过期内容能覆盖成功 —— 这正是乐观锁要防的事。
    4. 提交，再剪枝。
    """
    if section.section_kind == SectionKind.references.value:
        raise ApiError(
            400,
            "SECTION_READONLY",
            "参考文献由引用池自动生成，不能回滚到历史版本",
        )

    snapshot(db, section, reason="restore", editor=editor)

    section.content = version.content
    # 标题一起回滚：它不在 content 里，不回滚就是「一半对一半错」
    if (version.title or "").strip() != "":
        section.title = version.title
    section.revision = section.revision + 1
    db.commit()
    db.refresh(section)

    removed = prune(db, section.id)
    if removed > 0:
        db.commit()
        logger.info("章节 %s 的版本历史剪掉 %d 条", section.id, removed)
    return section


def version_brief(version: PaperSectionVersion) -> dict[str, Any]:
    """版本条目 → 列表用的概要（不带全文）。

    ## 为什么不带全文

    20 条 × 每章几千字 = 一份几十 KB 的响应，而列表上一个字都不显示全文
    （只显示字数与前 60 字预览）。要 diff 时前端再单独取那一版全文
    —— 但为了少一个接口，这里把**正文带上**，因为 diff 需要两侧全文，
    而「编辑中 vs 历史版」的对比必须在客户端做（后端不知道用户手里改了什么）。

    折中：列表接口带全文，但限制条数（20）与单条长度（`PREVIEW_CHARS` 之外的
    全文仍返回）。实测一篇 7 章稿子的全部历史约 300 KB —— 一次性可接受，
    比点一次「看差异」就等一次往返好。
    """
    return {
        "id": version.id,
        "title": version.title,
        "content": version.content,
        # 富文本正文里标签不算字（B4-11）
        "chars": plain_chars(version.content),
        "revision": version.revision,
        "reason": version.reason,
        "editor_id": version.editor_id,
        "created_at": version.created_at,
    }
