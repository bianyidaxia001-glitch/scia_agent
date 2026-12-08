"""实验图表的上传与清理（菜单 #6 左栏）。

## 为什么单独一个模块

`experiment.py` 管的是记录本身的增删改查；图表是「记录挂载的附件」，
有自己的文件校验、存储路径、清理规则。混在一起会让那个已够长的模块更难读。

## 存储路径为什么带 record_id

`experiment-figures/{record_id}/{owner_id}/{uuid}.{ext}`。

早先图表提取（pdf-images）按 owner 分层，结果删主记录时没法判断哪些文件属于它，
只能留在磁盘上无限堆积。这里一开始就按 record_id 分层，
于是「删实验记录 → 删该目录」是一步到位的关系，不依赖在 JSON 里逐个核对。

## figure_refs 里存什么

只存 `{key, name, size}` 三个字段：`key` 是存储键（真相），
`name` 是用户看到的原始文件名，`size` 用于前端展示体积。
**不存完整 URL**——URL 是展示层的事，存进数据库会在换部署前缀（如 /scia/）后失效。
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.experiment import ExperimentRecord
from app.models.user import User
from app.services import experiment as experiment_service
from app.services import storage

logger = logging.getLogger(__name__)

#: 只接受位图。SVG 被排除是有意的——它可以内嵌 script，当作图片直接返回会有 XSS 风险。
ALLOWED_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})

#: 单张上限。实验图表是从仪器或截图来的，10MB 足够，再大多半是误传了原始大图。
MAX_FIGURE_BYTES = 10 * 1024 * 1024

#: 一条记录最多挂多少张。前端一次渲染全部缩略图，无上限会拖垮页面。
MAX_FIGURES_PER_RECORD = 20


def figures_prefix(record_id: uuid.UUID) -> str:
    """该记录的图表存储前缀，删除记录时按它整目录清理。"""
    return f"experiment-figures/{record_id}"


def clear_figures(record_id: uuid.UUID) -> int:
    """清空该记录的全部图表文件，返回删除数量。

    只删磁盘文件；`figure_refs` 字段由调用方一并清空（记录本身要删时不必管）。
    """
    return storage.delete_tree(figures_prefix(record_id))


def figure_url(key: str) -> str:
    """把存储键转成可访问的接口路径。

    复用 `/pdf_images/{key}` 这个通用取文件接口：它内部只做
    `storage.resolve(key)` + `FileResponse`，不限定键的来源，
    并且已经有目录穿越防护与鉴权测试。为实验图表再写一个一模一样的接口
    只会多一处要维护的重复代码。
    """
    return f"/api/v1/pdf_images/{key}"


def _refs(record: ExperimentRecord) -> list[dict]:
    """取当前的 figure_refs；字段可能为 None（老数据）。"""
    return list(record.figure_refs or [])


def _build_derived_from(
    db: Session,
    *,
    record: ExperimentRecord,
    compare_at: str | None,
    figure_draft_key: str | None,
    source_doc_ids: list[uuid.UUID] | None,
) -> dict:
    """组装一条追溯信息（B5-23）。

    ## 为什么允许全空的字段

    图不一定是「对比出来的」：用户也可能直接从绘图页拖一张自己的示意图进来。
    那种图的 `derived_from` 只有 `record_id`（它总归属于某条实验记录），
    其余为空 —— 如实表达「这张图与对比无关」，比伪造一个假的对比时间好。

    ## `compare_at` 只在没传时用当前时间

    传了就用传的：用户可能在对比页停留很久才出图，
    用「上传时刻」会与「对比时刻」差出十几分钟，而追溯要的是后者。
    """
    from app.models.research import TopicPlan

    resolved_docs: list[str] = []
    if source_doc_ids:
        resolved_docs = [str(item) for item in source_doc_ids]
    elif record.topic_plan_id is not None:
        # 兜底：从选题方案的支撑文献推。`evidence` 形如
        # [{"document_id": "...", "title": "...", ...}]，去重后保留顺序。
        plan = db.get(TopicPlan, record.topic_plan_id)
        if plan is not None:
            seen: set[str] = set()
            for item in plan.evidence or []:
                doc_id = str(item.get("document_id") or "").strip()
                if doc_id and doc_id not in seen:
                    seen.add(doc_id)
                    resolved_docs.append(doc_id)

    from app.models.user import utcnow

    return {
        "record_id": str(record.id),
        "compare_at": compare_at or utcnow().isoformat(),
        "figure_draft_key": figure_draft_key,
        "source_doc_ids": resolved_docs,
    }


def add_figure(
    db: Session,
    *,
    user: User,
    record_id: uuid.UUID,
    stream: BinaryIO,
    filename: str,
    figure_draft_key: str | None = None,
    compare_at: str | None = None,
    source_doc_ids: list[uuid.UUID] | None = None,
) -> ExperimentRecord:
    """给实验记录追加一张图表，返回更新后的记录。

    校验顺序刻意如此：先验权限（越权一律 404，不泄露记录是否存在），
    再验格式，最后才落盘。反过来会让越权请求也能写文件。

    ## 追溯链（B5-23，2026-12-08）

    每张图除了 `{key, name, size}`，还写一条 `derived_from`：

        {"record_id": "...", "compare_at": "...",
         "figure_draft_key": "...", "source_doc_ids": ["..."]}

    回答的是「这张图是怎么来的」：哪个实验记录的哪次对比、对比用了哪几篇文献。
    没有它时，PPT 里放了一张图、三个月后要写方法部分，只能靠回忆。

    **`source_doc_ids` 有两个来源，优先用调用方传的**：
      · 前端传 —— 用户出图时看的是哪次对比，这是最准确的；
      · 服务端从 `topic_plan.evidence` 推导 —— 兜底，保证即使前端不传也有链。
    两者都不为空时用前者的理由：用户可能在对比页手选了文献，
    那与「方案当时引用的文献」不是同一批，记错了会让追溯指向没看过的文章。
    """
    record = experiment_service.get_record(db, user=user, record_id=record_id)

    safe_name = (filename or "").strip() or "未命名图片"
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ApiError(
            415,
            "UNSUPPORTED_IMAGE_TYPE",
            f"仅支持 PNG / JPG / WEBP 图片，收到的是「{suffix or '无扩展名'}」",
        )

    refs = _refs(record)
    if len(refs) >= MAX_FIGURES_PER_RECORD:
        raise ApiError(
            400,
            "TOO_MANY_FIGURES",
            f"一条记录最多上传 {MAX_FIGURES_PER_RECORD} 张图表，请先删除不需要的",
        )

    try:
        stored = storage.save_stream(
            stream,
            filename=safe_name,
            owner_id=user.id,
            max_bytes=MAX_FIGURE_BYTES,
            prefix=figures_prefix(record_id),
        )
    except storage.FileTooLargeError as exc:
        raise ApiError(413, "IMAGE_TOO_LARGE", f"图片超过 10MB 限制：{exc}") from exc
    except storage.StorageError as exc:
        raise ApiError(500, "STORAGE_FAILED", f"图片保存失败：{exc}") from exc

    refs.append(
        {
            "key": stored.key,
            "name": stored.name,
            "size": stored.size,
            # 追溯链（B5-23）：见 docstring。字段名与计划表一致。
            "derived_from": _build_derived_from(
                db,
                record=record,
                compare_at=compare_at,
                figure_draft_key=figure_draft_key,
                source_doc_ids=source_doc_ids,
            ),
        }
    )
    record.figure_refs = refs
    db.commit()
    db.refresh(record)
    logger.info("实验记录 %s 追加图表 key=%s", record_id, stored.key)
    return record


def remove_figure(
    db: Session, *, user: User, record_id: uuid.UUID, key: str
) -> ExperimentRecord:
    """移除一张图表：从 figure_refs 摘掉，并删除磁盘文件。

    只允许删本记录自己目录下的键。否则传入别的记录的 key 就能删别人的图
    ——`figure_refs` 的成员校验挡住了这一层。
    """
    record = experiment_service.get_record(db, user=user, record_id=record_id)
    refs = _refs(record)

    remaining = [r for r in refs if r.get("key") != key]
    if len(remaining) == len(refs):
        # 不在该记录的引用列表里：可能是已经被删过，也可能想删别人的图。
        # 两种情况都不该透露更多信息，统一按「没找到」处理。
        raise ApiError(404, "FIGURE_NOT_FOUND", "这张图表不在该实验记录下")

    storage.delete(key)
    record.figure_refs = remaining
    db.commit()
    db.refresh(record)
    logger.info("实验记录 %s 移除图表 key=%s", record_id, key)
    return record
