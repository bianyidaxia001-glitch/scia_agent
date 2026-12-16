"""答辩模拟（P2，2026-12-16）。

## 它是什么

选一篇论文草稿或一份综述 → 一条 prompt 推演 **15 个答辩可能被问的问题**：
每条带 `question` / `why_asked` / `answer_points[3]` / `risk_level`。

**它不是导师**：页头与导出都写明「按论文内容推演的问题，不替代真实答辩」。

## 源内容怎么取

| 源 | 取什么 | 截断 |
|---|---|---|
| 论文草稿（`paper_drafts`） | 各章 `title + content`（按 `order_index`） | 拼完截到 `MAX_MATERIAL_CHARS`（12000 字） |
| 综述（`reviews`） | `content.sections[].heading + content` | 同上 |

**空内容直接 422**（`NO_CONTENT`）—— 没有任何正文就没什么可问的，不该花一次模型调用。
「0 篇草稿时按钮禁用并说明」是前端的事；这里守的是服务层（绕过前端直接打 API）。

## 答案要点：`answer_points` 恰好 3 条

提示词要求「恰好 3 条」，但**模型会漂移**（给 2 条或 4 条）。归一化规则：
- 非空字符串的前 5 条都保留（不截到 3 —— 多给的不算错）；
- 少于 3 条时**不补**（补 = 编造）；
- 空 → `[]`，前端显示「（模型没给要点）」。

## 风险等级

`high` / `medium` / `low` 三档。模型给了别的词 → 归到 `medium`（不丢弃这条）。

## 「加入待办」

`question.todo` 是每条的布尔位（默认 False），由 `PATCH .../questions/{index}` 切换；
不建第二张表 —— 15 条以内的小数组，判「有没有待办」是前端过滤一下的事。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.defense import (
    DEFENSE_FAILED,
    DEFENSE_GENERATING,
    DEFENSE_READY,
    RISK_HIGH,
    RISK_LOW,
    RISK_MEDIUM,
    SOURCE_PAPER,
    SOURCE_REVIEW,
    DefenseSet,
    new_question,
)
from app.models.paper import PaperDraft
from app.models.review import Review
from app.models.user import User, UserRole, utcnow
from app.services import paper as paper_service
from app.services import prompt_store
from app.services.llm import LLMError, chat_json

logger = logging.getLogger(__name__)

#: 一次模拟的目标条数（提示词里要求 15，归一化时也按这个封顶）
TARGET_QUESTIONS = 15

#: 进提示词的正文上限（字符）。12000 字 ≈ 6000–8000 token，加 15 条输出在
#: 常规上下文内；再长就该「按节答辩」而不是整篇，不在这版里做。
MAX_MATERIAL_CHARS = 12000

#: 关键概念上限（条 / 每条字数）
MAX_CONCEPTS = 5
MAX_CONCEPT_CHARS = 40

#: 每条问题的答案要点上限（多给的保留，但不想要 20 条）
MAX_POINTS = 5

#: 单条问题/要点的字数上限（防模型的长篇大论撑爆展示）
MAX_QUESTION_CHARS = 200
MAX_POINT_CHARS = 160

_SOURCE_LABELS = {SOURCE_PAPER: "论文草稿", SOURCE_REVIEW: "文献综述"}
_RISKS = {RISK_HIGH, RISK_MEDIUM, RISK_LOW}


# ---------------------------------------------------------------------------
# 源内容
# ---------------------------------------------------------------------------


def _clean(text: str) -> str:
    return " ".join(str(text or "").split()).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n\n（正文超长，已截断）"


def _collect_paper(db: Session, owner: User, source_id: uuid.UUID) -> tuple[str, str]:
    draft = paper_service.get_owned_draft(db, source_id, owner)
    sections = paper_service.get_sections(db, draft.id)
    blocks: list[str] = []
    for section in sections:
        body = _clean(section.content)
        if body == "":
            continue
        blocks.append(f"## {section.title}\n{body}")
    return draft.title, "\n\n".join(blocks)


def _collect_review(db: Session, owner: User, source_id: uuid.UUID) -> tuple[str, str]:
    review = db.get(Review, source_id)
    if review is None or (review.owner_id != owner.id and owner.role != UserRole.admin.value):
        raise ApiError(404, "REVIEW_NOT_FOUND", "综述不存在或您无权访问")
    content = review.content if isinstance(review.content, dict) else {}
    blocks: list[str] = []
    for section in content.get("sections") or []:
        if not isinstance(section, dict):
            continue
        body = _clean(section.get("content"))
        if body == "":
            continue
        heading = _clean(section.get("heading")) or "未命名章节"
        blocks.append(f"## {heading}\n{body}")
    return review.title, "\n\n".join(blocks)


def _collect_source(db: Session, owner: User, source_type: str, source_id: str) -> tuple[str, str, str]:
    """返回 (source_title, material, source_label)。"""
    if source_type not in (SOURCE_PAPER, SOURCE_REVIEW):
        raise ApiError(422, "UNKNOWN_SOURCE", f"不支持的来源类型：{source_type}")
    try:
        key = uuid.UUID(str(source_id))
    except (ValueError, AttributeError):
        raise ApiError(404, "SOURCE_NOT_FOUND", "来源不存在或您无权访问") from None
    if source_type == SOURCE_PAPER:
        title, material = _collect_paper(db, owner, key)
    else:
        title, material = _collect_review(db, owner, key)
    return title, _truncate(material, MAX_MATERIAL_CHARS), _SOURCE_LABELS[source_type]


def normalize_concepts(raw: list[str] | None) -> list[str]:
    """去空白、去重、限 5 条、每条 ≤ 40 字。"""
    result: list[str] = []
    for item in raw or []:
        text = _clean(item)[:MAX_CONCEPT_CHARS]
        if text == "" or text in result:
            continue
        result.append(text)
        if len(result) >= MAX_CONCEPTS:
            break
    return result


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------


def _normalize_question(raw: Any) -> dict[str, Any] | None:
    """把模型给的一条规整成标准结构；认不出返回 None（丢弃这一条）。"""
    if not isinstance(raw, dict):
        return None
    question = _clean(raw.get("question"))[:MAX_QUESTION_CHARS]
    if question == "":
        return None
    why = _clean(raw.get("why_asked"))[:MAX_QUESTION_CHARS]
    points_raw = raw.get("answer_points")
    points: list[str] = []
    if isinstance(points_raw, list):
        for item in points_raw:
            text = _clean(item)[:MAX_POINT_CHARS]
            if text and text not in points:
                points.append(text)
            if len(points) >= MAX_POINTS:
                break
    risk = str(raw.get("risk_level") or "").strip().lower()
    if risk not in _RISKS:
        risk = RISK_MEDIUM
    return new_question(question=question, why_asked=why, answer_points=points, risk_level=risk)


def normalize_questions(payload: Any) -> list[dict[str, Any]]:
    """从模型的 JSON 里取出问题列表（最多 15 条、按风险从高到低排）。"""
    raw_list = payload.get("questions") if isinstance(payload, dict) else payload
    if not isinstance(raw_list, list):
        return []
    result: list[dict[str, Any]] = []
    for item in raw_list:
        normalized = _normalize_question(item)
        if normalized is not None:
            result.append(normalized)
        if len(result) >= TARGET_QUESTIONS:
            break
    order = {RISK_HIGH: 0, RISK_MEDIUM: 1, RISK_LOW: 2}
    # 稳定排序：同风险保持模型给的顺序
    result.sort(key=lambda item: order.get(item["risk_level"], 1))
    return result


# ---------------------------------------------------------------------------
# 创建 / 填充
# ---------------------------------------------------------------------------


def create_defense_set(
    db: Session,
    *,
    owner: User,
    source_type: str,
    source_id: str,
    concepts: list[str] | None = None,
) -> DefenseSet:
    """建一份 generating 状态的题集（空壳）。源为空会抛 422。"""
    source_title, material, _label = _collect_source(db, owner, source_type, source_id)
    if material.strip() == "":
        raise ApiError(
            422,
            "NO_CONTENT",
            "这份稿件还没有正文（章节都是空的），先去写几章再来模拟答辩",
        )
    picked = normalize_concepts(concepts)
    defense_set = DefenseSet(
        owner_id=owner.id,
        source_type=source_type,
        source_id=str(source_id),
        source_title=source_title[:500],
        title=f"答辩模拟：{source_title}"[:300],
        concepts=picked,
        questions=[],
        status=DEFENSE_GENERATING,
    )
    db.add(defense_set)
    db.commit()
    db.refresh(defense_set)
    return defense_set


def fill_defense(db: Session, defense_set: DefenseSet, *, llm_client=None) -> DefenseSet:
    """调一次模型生成 15 条问题。失败 → status=failed + error，并抛 ApiError。"""
    owner = db.get(User, defense_set.owner_id)
    if owner is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    _title, material, label = _collect_source(
        db, owner, defense_set.source_type, defense_set.source_id
    )
    if material.strip() == "":
        defense_set.status = DEFENSE_FAILED
        defense_set.error = "稿件正文为空，无法出题"
        defense_set.updated_at = utcnow()
        db.commit()
        raise ApiError(422, "NO_CONTENT", "这份稿件还没有正文（章节都是空的），先去写几章再来模拟答辩")

    concepts = list(defense_set.concepts or [])
    concept_text = "、".join(concepts) if concepts else "（未补充）"

    system = prompt_store.load("defense", "system")
    user = prompt_store.load("defense", "user").format(
        source_label=label,
        title=defense_set.source_title,
        concepts=concept_text,
        content=material,
    )
    try:
        payload, model_name = chat_json(
            system=system, user=user, client=llm_client, max_tokens=4000
        )
    except LLMError as exc:
        defense_set.status = DEFENSE_FAILED
        defense_set.error = f"模型调用失败：{exc}"
        defense_set.updated_at = utcnow()
        db.commit()
        raise ApiError(502, "LLM_FAILED", f"模型调用失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 任何模型侧异常都落 failed
        logger.exception("答辩模拟生成失败 id=%s", defense_set.id)
        defense_set.status = DEFENSE_FAILED
        defense_set.error = f"生成过程出错：{exc}"
        defense_set.updated_at = utcnow()
        db.commit()
        raise ApiError(500, "DEFENSE_FAILED", f"生成过程出错：{exc}") from exc

    questions = normalize_questions(payload)
    if not questions:
        defense_set.status = DEFENSE_FAILED
        defense_set.error = "模型没有返回可解析的问题（JSON 结构不对）"
        defense_set.updated_at = utcnow()
        db.commit()
        raise ApiError(502, "EMPTY_RESULT", "模型没有返回可解析的问题，请重试")

    defense_set.questions = questions
    defense_set.model = model_name
    defense_set.prompt_version = prompt_store.version_of("defense")
    defense_set.status = DEFENSE_READY
    defense_set.error = None
    defense_set.updated_at = utcnow()
    db.commit()
    db.refresh(defense_set)
    return defense_set


# ---------------------------------------------------------------------------
# 编辑（加入待办）/ 序列化 / 导出
# ---------------------------------------------------------------------------


def update_question(
    db: Session, defense_set: DefenseSet, *, index: int, todo: bool
) -> DefenseSet:
    """切换某一条的「加入待办」。index 越界 → 404。"""
    questions = [dict(item) for item in (defense_set.questions or [])]
    if index < 0 or index >= len(questions):
        raise ApiError(404, "QUESTION_NOT_FOUND", "这条问题不存在")
    questions[index]["todo"] = bool(todo)
    defense_set.questions = questions
    defense_set.updated_at = utcnow()
    db.commit()
    db.refresh(defense_set)
    return defense_set


def serialize(defense_set: DefenseSet) -> dict[str, Any]:
    return {
        "id": str(defense_set.id),
        "source_type": defense_set.source_type,
        "source_id": defense_set.source_id,
        "source_title": defense_set.source_title,
        "title": defense_set.title,
        "concepts": list(defense_set.concepts or []),
        "questions": list(defense_set.questions or []),
        "question_count": len(defense_set.questions or []),
        "todo_count": sum(1 for item in (defense_set.questions or []) if item.get("todo")),
        "status": defense_set.status,
        "error": defense_set.error,
        "model": defense_set.model,
        "prompt_version": defense_set.prompt_version,
        "created_at": defense_set.created_at,
        "updated_at": defense_set.updated_at,
    }


def summary_of(defense_set: DefenseSet) -> dict[str, Any]:
    return {
        "id": str(defense_set.id),
        "title": defense_set.title,
        "source_type": defense_set.source_type,
        "source_title": defense_set.source_title,
        "question_count": len(defense_set.questions or []),
        "todo_count": sum(1 for item in (defense_set.questions or []) if item.get("todo")),
        "status": defense_set.status,
        "created_at": defense_set.created_at,
        "updated_at": defense_set.updated_at,
    }


_RISK_LABELS = {RISK_HIGH: "高风险", RISK_MEDIUM: "中风险", RISK_LOW: "低风险"}


def to_markdown(defense_set: DefenseSet) -> str:
    """导出 Markdown（粘贴进 Notion / Obsidian / 文档都能直接读）。"""
    lines: list[str] = [f"# {defense_set.title}", ""]
    source_label = _SOURCE_LABELS.get(defense_set.source_type, defense_set.source_type)
    lines.append(f"- 来源：{source_label}「{defense_set.source_title}」")
    if defense_set.concepts:
        lines.append(f"- 关键概念：{'、'.join(defense_set.concepts)}")
    if defense_set.model:
        lines.append(f"- 模型：{defense_set.model}")
    lines.append("")
    lines.append("> 按稿件内容推演的问题，不替代真实答辩。")
    lines.append("")

    for number, item in enumerate(defense_set.questions or [], start=1):
        risk = _RISK_LABELS.get(str(item.get("risk_level")), "中风险")
        mark = "【待办】" if item.get("todo") else ""
        lines.append(f"## {number}. {mark}{item.get('question') or ''}（{risk}）")
        if item.get("why_asked"):
            lines.append(f"**为什么会被问**：{item.get('why_asked')}")
        points = item.get("answer_points") or []
        if points:
            lines.append("")
            lines.append("**答案要点**：")
            for point in points:
                lines.append(f"- {point}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
