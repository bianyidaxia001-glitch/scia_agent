"""科研 Idea 生成、评分、推送与反馈（FR3.1—FR3.4）。

设计原则：
- **有据可依**：Idea 必须基于文献片段生成，相关文献引用带 chunk 锚点（可定位回原文）；
  未配置大模型时明确拒绝（422），不用规则拼凑内容冒充模型输出；
- **评分可复核**：四维评分（新颖性/可行性/影响面/合规）全部为确定性规则计算，
  `score_reason` 逐项写明依据；模型自评分单独保存用于 FR4.3 的 A/B 对照；
- **推送有依据**：按用户订阅的标签/分类匹配后逐条记录推送结果（IdeaPush），
  邮件通道未配置时记为 skipped 而非假装成功。
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NoReturn

from fastapi import Request
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.audit import AuditAction
from app.models.brief import DeliveryChannel, DeliveryStatus
from app.models.idea import Idea, IdeaFeedback, IdeaPush, IdeaStatus, IdeaSubscription
from app.models.user import User, UserRole, UserStatus, utcnow
from app.services import overrides, preference_hint, prompts, query_expansion, rag
from app.services.audit import record_audit
from app.services.delivery import EmailSender, smtp_sender
from app.services.llm import LLMError, chat_json
from app.services.llm_providers import default_model_name
from app.services.metadata.dedup import normalize_tags, tags_to_text

logger = logging.getLogger(__name__)


class GenerationCancelled(Exception):
    """生成被用户取消（B2-7）。

    业务层的中断信号，与 `paper.GenerationCancelled` / `review.JobCancelled` /
    `job_runner.JobCancelled` 各一个类不是重复：业务层不该知道 job 的存在，
    翻译在 handler 里做。
    """


CITATION_RE = re.compile(r"\[(K\d+)\]")
TEXT_FIELDS = (
    "title",
    "summary",
    "problem",
    "method",
    "innovation",
    "feasibility",
    "resources",
    "risks",
)
# 可行性维度中「方法是否落到可执行」的判定线索
CONCRETE_HINTS = ("参数", "区间", "范围", "表征", "测试", "实验", "样品", "设备", "指标", "对照")
MAX_TAGS = 8
MAX_TITLE = 256
MAX_CATEGORY = 64


# --------------------------------------------------------------------------------------
# 可见性与权限
# --------------------------------------------------------------------------------------


def visible_condition(user: User):
    """Idea 可见范围：管理员全部；创建者本人全部；已发布的对已审核会员可见（访客除外）。"""
    if user.role == UserRole.admin.value:
        return true()
    if user.role == UserRole.guest.value:
        return or_(Idea.owner_id == user.id)
    return or_(Idea.owner_id == user.id, Idea.status == IdeaStatus.published.value)


def is_visible(user: User, idea: Idea) -> bool:
    """单条可见性判定。"""
    if user.role == UserRole.admin.value or idea.owner_id == user.id:
        return True
    if user.role == UserRole.guest.value:
        return False
    return idea.status == IdeaStatus.published.value


def can_modify(user: User, idea: Idea) -> bool:
    """是否可修改/发布（仅创建者或管理员）。"""
    return user.role == UserRole.admin.value or idea.owner_id == user.id


# --------------------------------------------------------------------------------------
# 可解释评分（规则基线）
# --------------------------------------------------------------------------------------


@dataclass(slots=True)
class ScoreResult:
    """四维评分结果。"""

    novelty: float
    feasibility: float
    impact: float
    compliance: float
    total: float
    reason: dict[str, Any]


def _join_text(payload: dict[str, Any]) -> str:
    return "\n".join(str(payload.get(field) or "") for field in TEXT_FIELDS)


def score_idea(
    payload: dict[str, Any],
    *,
    related_docs: list[dict],
    context: list[tuple[str, str]],
    weights: list[float] | None = None,
) -> ScoreResult:
    """按确定性规则为 Idea 打分。

    - 新颖性：1 − 与最相似资料片段的关键词覆盖率（越不像已有片段越高）；
    - 可行性：是否带可溯源引用 + 方法描述是否足够具体 + 是否含可测量线索；
    - 影响面：领域关键词命中数（3 个即满分）；
    - 合规：命中明显违规表述则记 0（仅最低限度筛查，不替代人工合规审查）。

    `weights` 为空时取环境变量默认；FR4.4 的「再校准」会以运行时覆盖值传入，
    因此**被采纳的迭代会真实改变评分**，且实际使用的权重会被记入 `score_reason`。
    """
    settings = get_settings()
    effective_weights = list(weights) if weights and len(weights) == 4 else list(settings.idea_weights)
    text = _join_text(payload)

    # 新颖性
    idea_terms = set(rag.tokenize(text)) or {""}
    worst_overlap = 0.0
    worst_title = ""
    for key, chunk_text in context:
        chunk_terms = set(rag.tokenize(chunk_text))
        overlap = len(idea_terms & chunk_terms) / len(idea_terms)
        if overlap > worst_overlap:
            worst_overlap = overlap
            worst_title = key
    novelty = round(max(0.0, 1.0 - worst_overlap), 4)

    # 可行性
    method = str(payload.get("method") or "")
    has_reference = bool(related_docs)
    concrete_method = len(method) >= 60
    measurable = bool(re.search(r"\d", method)) or any(hint in method for hint in CONCRETE_HINTS)
    feasibility = round(
        (0.4 if has_reference else 0.0)
        + (0.3 if concrete_method else 0.0)
        + (0.3 if measurable else 0.0),
        4,
    )

    # 影响面
    focus_text = " ".join(
        str(payload.get(field) or "") for field in ("title", "summary", "innovation")
    )
    matched_keywords = [word for word in settings.idea_domain_keywords if word in focus_text]
    impact = round(min(1.0, len(matched_keywords) / 3), 4)

    # 合规
    hits = [word for word in settings.idea_blocklist if word in text]
    compliance = 0.0 if hits else 1.0

    total = round(
        effective_weights[0] * novelty
        + effective_weights[1] * feasibility
        + effective_weights[2] * impact
        + effective_weights[3] * compliance,
        4,
    )

    reason = {
        "weights": {
            "novelty": effective_weights[0],
            "feasibility": effective_weights[1],
            "impact": effective_weights[2],
            "compliance": effective_weights[3],
        },
        "novelty": {
            "score": novelty,
            "max_overlap": round(worst_overlap, 4),
            "most_similar_block": worst_title,
            "note": "新颖性 = 1 − 与最相似资料片段的关键词覆盖率（越不像既有片段越高）",
        },
        "feasibility": {
            "score": feasibility,
            "checks": {
                "有可溯源引用": has_reference,
                "方法描述足够具体（≥60 字）": concrete_method,
                "含可测量线索（数字或参数/表征等关键词）": measurable,
            },
        },
        "impact": {"score": impact, "matched_keywords": matched_keywords},
        "compliance": {
            "score": compliance,
            "hit_terms": hits,
            "note": "仅筛查明显违规表述，不替代人工合规审查",
        },
        "total_formula": (
            f"{effective_weights[0]}*novelty + {effective_weights[1]}*feasibility "
            f"+ {effective_weights[2]}*impact + {effective_weights[3]}*compliance"
        ),
        "llm_self_score": payload.get("self_score") if isinstance(payload.get("self_score"), dict) else None,
    }
    return ScoreResult(
        novelty=novelty,
        feasibility=feasibility,
        impact=impact,
        compliance=compliance,
        total=total,
        reason=reason,
    )


# --------------------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------------------


def _fail(
    db: Session,
    *,
    actor: User,
    idea: Idea,
    message: str,
    status_code: int,
    code: str,
    request: Request | None = None,
) -> NoReturn:
    """失败落账（保留错误原因，便于排查），不产出任何编造内容。"""
    idea.status = IdeaStatus.archived.value
    idea.error = message
    db.commit()
    record_audit(
        db,
        action=AuditAction.idea_generate,
        result="failure",
        actor=actor,
        target_type="idea",
        target_id=idea.id,
        reason=message[:500],
        request=request,
    )
    raise ApiError(status_code, code, message)


def generate_idea(
    db: Session,
    *,
    actor: User,
    topic: str,
    doc_ids: list | None = None,
    tag: str | None = None,
    year: int | None = None,
    category: str | None = None,
    max_documents: int | None = None,
    max_chunks: int | None = None,
    llm_client=None,
    request: Request | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    on_created: Callable[[Idea], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> Idea:
    """基于文献片段生成科研 Idea（含可解释评分与可溯源相关文献）。

    ## 三个可选钩子（B2-7，2026-12-04）

    - `on_progress`：3 个阶段（筛片段 / 生成 / 评分）。异步浮窗靠它显示进度 ——
      IDEA 是单次大模型调用 + 一次确定性评分，40–90 秒，没有阶段的话用户
      只能看一个不动的转圈。
    - `on_created`：`Idea` 行在调模型**之前**就建好了（`_fail` 要往里写原因）。
      把 id 尽早交给 job，取消时才能定位并删掉那条半成品。
    - `should_cancel`：在**阶段之间**问。大模型调用本身不可中断，所以取消
      最晚在这一步返回后生效；已落库的内容不受影响（这里是先建空行，
      取消后就删掉，不存在「删了一半」）。

    加这三个参数而不改默认行为：不传时与改造前完全一致
    （`test_ideas.py` 的 30 多条用例零改动）。
    """
    settings = get_settings()
    started = time.perf_counter()
    max_documents = max_documents or settings.IDEA_MAX_DOCUMENTS
    max_chunks = max_chunks or settings.IDEA_MAX_CHUNKS

    if on_progress is not None:
        on_progress("正在筛选相关文献片段", 0, 3)

    # 传 topic：按主题相关性选文献，而不是按入库时间取前 N 篇。
    # 详见 rag.select_documents 的注释（不传 topic 会拿最近入库的那批文献硬生成，
    # 实测出现「金融 + 增材制造」两个领域并列的 IDR）。
    documents = rag.select_documents(
        db, user=actor, doc_ids=doc_ids, tag=tag, year=year, limit=max_documents, topic=topic
    )
    if not documents:
        raise ApiError(
            422,
            "NO_DOCUMENTS",
            "文献库里没有与该方向相关的文献。换个说法、或先导入这个方向的文献再试",
        )

    # 同 review.generate_review：走公共的 ensure_chunks，别在这里抄第二份循环。
    # 抄一份的后果是「公共函数优化了、这条路径没受益」，而选题/IDR 与综述同样是重路径。
    rag.ensure_chunks(db, documents)

    hits, expansion = query_expansion.search_with_expansion(
        db,
        user=actor,
        query=topic,
        document_ids=[document.id for document in documents],
        limit=max_chunks,
    )
    if not hits:
        raise ApiError(
            422,
            "NO_CHUNKS",
            "所选文献中没有与研究方向相关的片段，请先建立分块（重建分块）或调整研究方向表述",
        )

    context, registry = prompts.build_context_blocks(hits)
    context_pairs = [(f"K{index}", hit.chunk.text) for index, hit in enumerate(hits, start=1)]

    # 检查点 1：素材已备齐、模型还没调。此时取消没有任何成本。
    if should_cancel is not None and should_cancel():
        raise GenerationCancelled("已取消，未调用模型")

    idea = Idea(
        title=f"研究方案：{topic}"[:MAX_TITLE],
        owner_id=actor.id,
        tags=[],
        tags_text="",
        related_docs=[],
        category=category,
        # 创建瞬间还不知道最终用哪个模型，先记「默认会用的」；
        # 调用成功后 write back 真实 model_name（见下方 `idea.model = model_name`）。
        # 不用 settings.LLM_MODEL：那是旧单模型配置，配了 LLM_PROVIDERS 后会对不上，
        # 失败时快照里就会留下一个从没被调用过的模型名。
        model=default_model_name(),
        prompt_version=prompts.IDEA_PROMPT_VERSION,
    )
    db.add(idea)
    db.commit()
    db.refresh(idea)
    # 尽早把 id 交出去：`_fail` 会往这一行写原因（有意保留），
    # 而取消要删的是同一行 —— 没有 id 就只能瞎猜。
    if on_created is not None:
        on_created(idea)

    if on_progress is not None:
        on_progress("正在生成研究方案", 1, 3)

    # 偏好注入（B6-6，2026-12-08）。
    #
    # ## 默认是空串
    #
    # `hint_for_generation` 在开关关闭时**不查库**、直接返回空串 ——
    # 所以开关关闭的这条路径与改造前**完全等价**，A/B 的对照组是干净的。
    #
    # ## 为什么追加在 user prompt 末尾而不是改模板
    #
    # 模板在 `prompt_store` 里按版本号管理（`IDEA_PROMPT_VERSION`），
    # 改模板要让**所有**调用方一起变，而偏好是「按用户」的。
    # 追加在末尾不影响模板版本，也不影响没有偏好的用户。
    preference = preference_hint.hint_for_generation(db, user=actor)
    user_prompt = prompts.build_idea_user_prompt(topic=topic, context=context)
    if preference:
        user_prompt = f"{user_prompt}\n\n## 用户偏好（软信号，不得覆盖文献证据）\n{preference}"

    try:
        payload, model_name = chat_json(
            system=prompts.IDEA_SYSTEM,
            user=user_prompt,
            client=llm_client,
            # 推理型模型会先消耗推理 token，显式放宽避免 JSON 被截断
            max_tokens=6000,
        )
    except LLMError as exc:
        if exc.kind == "not_configured":
            _fail(
                db,
                actor=actor,
                idea=idea,
                message=str(exc),
                status_code=422,
                code="MODEL_NOT_CONFIGURED",
                request=request,
            )
        _fail(
            db,
            actor=actor,
            idea=idea,
            message=f"模型调用失败：{exc}",
            status_code=502,
            code="LLM_CALL_FAILED",
            request=request,
        )

    # 相关文献：优先取模型标注的引用键，全部无效时退回最相关片段（并如实标注来源）
    cited_keys = [
        str(key)
        for key in (payload.get("related_citation_keys") or [])
        if str(key) in registry
    ]
    related_source = "model_citations"
    if not cited_keys:
        cited_keys = [f"K{index}" for index in range(1, min(len(hits), 2) + 1)]
        related_source = "top_chunks"

    related_docs: list[dict] = []
    for key in dict.fromkeys(cited_keys):
        info = registry.get(key)
        if info is None:
            continue
        related_docs.append({"citation_key": key, **info})

    # 检查点 2：模型已返回、还没写库。此时取消要删掉那条空壳 Idea
    # （`on_created` 已经把 id 交给 job，handler 能定位）。
    if should_cancel is not None and should_cancel():
        raise GenerationCancelled("已取消，模型输出未采用")

    if on_progress is not None:
        on_progress("正在计算可解释评分", 2, 3)

    # 权重优先级：运行时覆盖（FR4.4 再校准后写入）> 环境变量默认
    score = score_idea(
        payload,
        related_docs=related_docs,
        context=context_pairs,
        weights=overrides.idea_weights(db),
    )
    score.reason["related_docs_source"] = related_source

    idea.title = (str(payload.get("title") or idea.title)).strip()[:MAX_TITLE]
    idea.summary = _clean_text(payload.get("summary"))
    idea.problem = _clean_text(payload.get("problem"))
    idea.method = _clean_text(payload.get("method"))
    idea.innovation = _clean_text(payload.get("innovation"))
    idea.feasibility = _clean_text(payload.get("feasibility"))
    idea.resources = _clean_text(payload.get("resources"))
    idea.risks = _clean_text(payload.get("risks"))
    idea.category = (str(payload.get("category") or category or "").strip()[:MAX_CATEGORY]) or None

    tags = normalize_tags([str(item) for item in (payload.get("tags") or []) if str(item).strip()])
    idea.tags = tags[:MAX_TAGS]
    idea.tags_text = tags_to_text(idea.tags)

    idea.related_docs = related_docs
    idea.score_novelty = score.novelty
    idea.score_feasibility = score.feasibility
    idea.score_impact = score.impact
    idea.score_compliance = score.compliance
    idea.score_total = score.total
    idea.score_reason = score.reason
    idea.model = model_name
    idea.generation_ms = int((time.perf_counter() - started) * 1000)
    idea.status = IdeaStatus.draft.value
    idea.error = None
    db.commit()
    db.refresh(idea)

    record_audit(
        db,
        action=AuditAction.idea_generate,
        result="success",
        actor=actor,
        target_type="idea",
        target_id=idea.id,
        detail={
            "topic": topic,
            "documents": len(documents),
            "context_chunks": len(hits),
            "model": model_name,
            "prompt_version": prompts.IDEA_PROMPT_VERSION,
            "score_total": idea.score_total,
            "related_docs": len(related_docs),
            "related_docs_source": related_source,
            "generation_ms": idea.generation_ms,
            # 如实记录主题检索是否用了跨语言/同义扩展
            "query_expansion": expansion.as_dict() if expansion is not None else None,
        },
        request=request,
    )
    if on_progress is not None:
        # 收尾报满：停在 2/3 会让浮窗显示「正在计算评分」而任务已经结束
        on_progress(f"已生成（评分 {idea.score_total}）", 3, 3)
    return idea


def _clean_text(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def update_idea(
    db: Session,
    *,
    idea: Idea,
    actor: User,
    changes: dict[str, Any],
    request: Request | None = None,
) -> Idea:
    """人工修订 Idea（标题/分类/标签/正文）。"""
    if idea.status == IdeaStatus.archived.value:
        raise ApiError(409, "INVALID_IDEA_STATUS", "已归档的 Idea 不可修改")

    applied: list[str] = []
    for field, value in changes.items():
        if field in TEXT_FIELDS:
            setattr(idea, field, _clean_text(value))
            applied.append(field)
        elif field == "category":
            idea.category = (str(value or "").strip()[:MAX_CATEGORY]) or None
            applied.append("category")
        elif field == "tags":
            idea.tags = normalize_tags([str(item) for item in value or []])[:MAX_TAGS]
            idea.tags_text = tags_to_text(idea.tags)
            applied.append("tags")

    if not applied:
        raise ApiError(422, "NOTHING_TO_UPDATE", "没有需要修改的内容")

    db.commit()
    db.refresh(idea)
    record_audit(
        db,
        action=AuditAction.idea_update,
        actor=actor,
        target_type="idea",
        target_id=idea.id,
        detail={"fields": sorted(applied)},
        request=request,
    )
    return idea


# --------------------------------------------------------------------------------------
# 分类推送（FR3.2）
# --------------------------------------------------------------------------------------


def matching_subscribers(db: Session, idea: Idea) -> list[tuple[User, list[str]]]:
    """按订阅偏好匹配接收者：标签交集或分类命中。创建者本人不再推送给自己。"""
    subscriptions = db.scalars(
        select(IdeaSubscription).where(IdeaSubscription.enabled.is_(True))
    ).all()

    idea_tags = {str(tag).lower() for tag in (idea.tags or [])}
    matches: list[tuple[User, list[str]]] = []
    for subscription in subscriptions:
        if subscription.user_id == idea.owner_id:
            continue
        user = db.get(User, subscription.user_id)
        if user is None or user.status != UserStatus.approved.value:
            continue

        sub_tags = {str(tag).lower() for tag in (subscription.tags or [])}
        matched = sorted(idea_tags & sub_tags)
        if idea.category and idea.category in (subscription.categories or []):
            matched.append(f"分类:{idea.category}")
        if matched:
            matches.append((user, sorted(set(matched))))
    return matches


def publish_idea(
    db: Session,
    *,
    idea: Idea,
    actor: User,
    email_sender: EmailSender | None = None,
    request: Request | None = None,
) -> tuple[Idea, list[IdeaPush]]:
    """发布 Idea 并按订阅推送（FR3.2）。"""
    if idea.status == IdeaStatus.published.value:
        raise ApiError(409, "ALREADY_PUBLISHED", "该 Idea 已发布")

    idea.status = IdeaStatus.published.value
    idea.published_at = utcnow()
    db.commit()
    db.refresh(idea)

    settings = get_settings()
    pushes: list[IdeaPush] = []
    for user, matched in matching_subscribers(db, idea):
        pushes.append(
            IdeaPush(
                idea_id=idea.id,
                user_id=user.id,
                channel=DeliveryChannel.inbox.value,
                status=DeliveryStatus.success.value,
                matched_tags=matched,
                reason="站内可见（按订阅标签/分类匹配）",
            )
        )
        if not settings.email_channel_ready:
            pushes.append(
                IdeaPush(
                    idea_id=idea.id,
                    user_id=user.id,
                    channel=DeliveryChannel.email.value,
                    status=DeliveryStatus.skipped.value,
                    matched_tags=matched,
                    reason="未配置 SMTP（SMTP_HOST/SMTP_FROM），已跳过邮件推送",
                )
            )
            continue

        sender = email_sender or smtp_sender
        try:
            sender(user.email, f"[科研 IDR] {idea.title}", render_idea_markdown(idea, []))
        except Exception as exc:  # noqa: BLE001 - 单收件人失败不影响其他人
            logger.warning("Idea 邮件推送失败 idea=%s to=%s error=%s", idea.id, user.email, exc)
            pushes.append(
                IdeaPush(
                    idea_id=idea.id,
                    user_id=user.id,
                    channel=DeliveryChannel.email.value,
                    status=DeliveryStatus.failed.value,
                    matched_tags=matched,
                    reason=str(exc)[:500],
                )
            )
        else:
            pushes.append(
                IdeaPush(
                    idea_id=idea.id,
                    user_id=user.id,
                    channel=DeliveryChannel.email.value,
                    status=DeliveryStatus.success.value,
                    matched_tags=matched,
                )
            )

    db.add_all(pushes)
    db.commit()

    record_audit(
        db,
        action=AuditAction.idea_publish,
        actor=actor,
        target_type="idea",
        target_id=idea.id,
        detail={
            "subscribers": len({push.user_id for push in pushes}),
            "pushes": len(pushes),
            "channels": sorted({push.channel for push in pushes}),
        },
        request=request,
    )
    return idea, pushes


# --------------------------------------------------------------------------------------
# 反馈（FR3.3 收藏/评论/评分）
# --------------------------------------------------------------------------------------


def upsert_feedback(
    db: Session,
    *,
    idea: Idea,
    actor: User,
    is_favorite: bool | None = None,
    rating: int | None = None,
    comment: str | None = None,
    request: Request | None = None,
) -> IdeaFeedback:
    """写入或更新当前用户对该 Idea 的收藏/评分/评论，并刷新聚合计数。"""
    if not is_visible(actor, idea):
        raise ApiError(404, "IDEA_NOT_FOUND", "Idea 不存在")

    feedback = db.scalar(
        select(IdeaFeedback).where(
            IdeaFeedback.idea_id == idea.id, IdeaFeedback.user_id == actor.id
        )
    )
    created = feedback is None
    if feedback is None:
        feedback = IdeaFeedback(idea_id=idea.id, user_id=actor.id)
        db.add(feedback)

    if is_favorite is not None:
        feedback.is_favorite = is_favorite
    if rating is not None:
        if not 1 <= rating <= 5:
            raise ApiError(422, "INVALID_RATING", "评分必须在 1—5 之间")
        feedback.rating = rating
    if comment is not None:
        text = comment.strip()
        feedback.comment = text or None

    db.commit()
    db.refresh(feedback)
    _refresh_feedback_counters(db, idea)

    record_audit(
        db,
        action=AuditAction.idea_feedback,
        actor=actor,
        target_type="idea",
        target_id=idea.id,
        detail={
            "created": created,
            "favorite": feedback.is_favorite,
            "rating": feedback.rating,
            "has_comment": bool(feedback.comment),
        },
        request=request,
    )
    return feedback


def _refresh_feedback_counters(db: Session, idea: Idea) -> None:
    """刷新收藏/评论/评分聚合值（列表页展示与「有效 Idea 占比」统计口径）。"""
    base = [IdeaFeedback.idea_id == idea.id]
    favorites = (
        db.scalar(
            select(func.count())
            .select_from(IdeaFeedback)
            .where(*base, IdeaFeedback.is_favorite.is_(True))
        )
        or 0
    )
    comments = (
        db.scalar(
            select(func.count())
            .select_from(IdeaFeedback)
            .where(*base, IdeaFeedback.comment.is_not(None))
        )
        or 0
    )
    rating_count = (
        db.scalar(
            select(func.count())
            .select_from(IdeaFeedback)
            .where(*base, IdeaFeedback.rating.is_not(None))
        )
        or 0
    )
    rating_avg = db.scalar(
        select(func.avg(IdeaFeedback.rating)).where(*base, IdeaFeedback.rating.is_not(None))
    )

    idea.favorites_count = int(favorites)
    idea.comments_count = int(comments)
    idea.rating_count = int(rating_count)
    idea.rating_avg = round(float(rating_avg), 2) if rating_avg is not None else None
    db.commit()


def feedback_stats(db: Session, *, owner_id=None) -> dict[str, Any]:
    """Idea 反馈统计（FR4.1 闭环反馈的量化输入）。"""
    conditions = []
    if owner_id is not None:
        conditions.append(Idea.owner_id == owner_id)

    total = db.scalar(select(func.count()).select_from(Idea).where(*conditions)) or 0
    published = (
        db.scalar(
            select(func.count())
            .select_from(Idea)
            .where(*conditions, Idea.status == IdeaStatus.published.value)
        )
        or 0
    )
    useful = (
        db.scalar(
            select(func.count())
            .select_from(Idea)
            .where(*conditions, or_(Idea.favorites_count > 0, Idea.rating_avg >= 3.5))
        )
        or 0
    )
    rows = db.scalars(select(Idea.rating_avg).where(*conditions, Idea.rating_avg.is_not(None))).all()
    return {
        "total": total,
        "published": published,
        "useful": useful,
        "useful_rate": round(useful / total, 4) if total else None,
        "rated_ideas": len(rows),
        "rating_avg": round(sum(rows) / len(rows), 2) if rows else None,
        "note": "「可用」口径：被收藏过或人工评分均值 ≥3.5（仅统计人工反馈，不含模型自评）",
    }


# --------------------------------------------------------------------------------------
# 订阅偏好（FR3.2 / FR4.2）
# --------------------------------------------------------------------------------------


def get_or_create_subscription(db: Session, user: User) -> IdeaSubscription:
    """读取或创建当前用户的 Idea 订阅偏好。"""
    subscription = db.scalar(select(IdeaSubscription).where(IdeaSubscription.user_id == user.id))
    if subscription is None:
        subscription = IdeaSubscription(user_id=user.id, tags=[], categories=[], tags_text="")
        db.add(subscription)
        db.commit()
        db.refresh(subscription)
    return subscription


def update_subscription(
    db: Session,
    *,
    subscription: IdeaSubscription,
    actor: User,
    tags: list[str] | None = None,
    categories: list[str] | None = None,
    enabled: bool | None = None,
    request: Request | None = None,
) -> IdeaSubscription:
    """更新订阅偏好。"""
    if tags is not None:
        subscription.tags = normalize_tags(tags)[:20]
        subscription.tags_text = tags_to_text(subscription.tags)
    if categories is not None:
        subscription.categories = [str(item).strip()[:MAX_CATEGORY] for item in categories if str(item).strip()][
            :20
        ]
    if enabled is not None:
        subscription.enabled = enabled

    db.commit()
    db.refresh(subscription)
    record_audit(
        db,
        action=AuditAction.idea_subscription,
        actor=actor,
        target_type="idea_subscription",
        target_id=subscription.id,
        detail={
            "tags": subscription.tags,
            "categories": subscription.categories,
            "enabled": subscription.enabled,
        },
        request=request,
    )
    return subscription


# --------------------------------------------------------------------------------------
# 导出（FR3.4）
# --------------------------------------------------------------------------------------


def render_idea_markdown(idea: Idea, feedbacks: list[IdeaFeedback] | None = None) -> str:
    """把 Idea 渲染为 Markdown（导出用；含评分依据与可溯源引用区间）。"""
    lines: list[str] = [f"# {idea.title}", ""]
    lines.append(
        f"- 状态：{idea.status}｜分类：{idea.category or '—'}｜标签：{'、'.join(idea.tags or []) or '—'}"
    )
    lines.append(
        f"- 综合评分：{idea.score_total}（新颖性 {idea.score_novelty}｜可行性 {idea.score_feasibility}"
        f"｜影响面 {idea.score_impact}｜合规 {idea.score_compliance}）"
    )
    lines.append(
        f"- 生成信息：模型 {idea.model or '—'}｜提示词 {idea.prompt_version or '—'}"
        f"｜耗时 {idea.generation_ms if idea.generation_ms is not None else '—'} ms"
    )
    lines.append("")

    sections = [
        ("一句话概述", idea.summary),
        ("科学/工程问题", idea.problem),
        ("方法路线", idea.method),
        ("创新点", idea.innovation),
        ("可行性分析", idea.feasibility),
        ("所需资源", idea.resources),
        ("风险与应对", idea.risks),
    ]
    for heading, value in sections:
        if value:
            lines.extend([f"## {heading}", "", str(value), ""])

    if idea.related_docs:
        lines.extend(["## 相关文献（可溯源）", ""])
        for item in idea.related_docs:
            authors = "、".join(str(a) for a in (item.get("authors") or [])) or "作者未知"
            lines.append(
                f"- [{item.get('citation_key')}] {item.get('document_title')}（{authors}，"
                f"{item.get('year') or '—'}，{item.get('venue') or '—'}）"
                f" 字符区间 {item.get('char_start')}–{item.get('char_end')}"
            )
        lines.append("")

    reason = idea.score_reason or {}
    if reason:
        lines.extend(["## 评分依据", ""])
        for key in ("novelty", "feasibility", "impact", "compliance"):
            detail = reason.get(key)
            if isinstance(detail, dict):
                lines.append(f"- {key}: {detail.get('score')} —— {detail}")
        if reason.get("llm_self_score"):
            lines.append(f"- 模型自评（仅作对照）：{reason['llm_self_score']}")
        lines.append("")

    if feedbacks:
        lines.extend(["## 人工反馈", ""])
        for item in feedbacks:
            lines.append(
                f"- 收藏：{'是' if item.is_favorite else '否'}｜评分：{item.rating or '—'}"
                f"｜评论：{item.comment or '—'}"
            )
        lines.append("")

    lines.append("> 说明：相关文献引用均带字符区间，可回到原文片段核对；评分依据为确定性规则计算结果。")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# 删除（2026-11-22 功能测试补：原来只有生成/修订/发布，误生成的 Idea 删不掉）
# --------------------------------------------------------------------------------------


def delete_idea(db: Session, *, idea: Idea) -> None:
    """删除 Idea 及其反馈、推送记录。

    外键在 SQLite 上不会自动级联（`PRAGMA foreign_keys` 默认关闭，且这些表没配
    relationship cascade），不显式清理就会留下孤儿行：反馈统计里继续计入一个已不存在的
    Idea，订阅推送列表也会多出一条指向空白的记录。所以按「子表 → 主表」的顺序删。

    审计日志不删 —— 删除动作本身要留痕，历史可追溯。
    """
    from sqlalchemy import delete as sa_delete

    db.execute(sa_delete(IdeaFeedback).where(IdeaFeedback.idea_id == idea.id))
    db.execute(sa_delete(IdeaPush).where(IdeaPush.idea_id == idea.id))
    db.delete(idea)
    db.commit()
