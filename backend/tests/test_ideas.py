"""科研 Idea 生成、评分、推送、反馈与导出的测试（FR3.1—FR3.4）。

重点验证：
- 评分完全确定性、可复核（四维 + 权重公式 + 逐项依据）；
- 未配置大模型时明确拒绝，不编造内容；
- 相关文献引用带 chunk 锚点（可定位回原文）；
- 推送按订阅标签/分类匹配，且未配置 SMTP 时邮件记为 skipped；
- 收藏/评论/评分形成闭环反馈，统计口径明确。
"""

import json
import re
import uuid

import pytest
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.models.idea import Idea, IdeaFeedback, IdeaPush, IdeaStatus
from app.models.user import UserRole, UserStatus
from app.services import ideas, prompts

IDEAS = "/api/v1/ideas"


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


@pytest.fixture
def small_chunks(monkeypatch):
    """缩小分块尺寸，使测试文献产生多个片段。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "CHUNK_SIZE", 140)
    monkeypatch.setattr(settings, "CHUNK_OVERLAP", 20)
    return settings


def _block_text(user_prompt: str, key: str) -> str:
    pattern = rf"\[{key}\][^\n]*\n正文片段：(.+?)(?:\n\n|\Z)"
    match = re.search(pattern, user_prompt, re.S)
    return (match.group(1) if match else "").strip()


@pytest.fixture
def idea_stub(monkeypatch):
    """替换大模型调用：基于被引用片段构造 Idea JSON（含自评分）。

    夹具创建时即安装默认桩（用例只需声明依赖即可）；需要构造边界场景时再调用返回值覆盖。
    """

    def _install(
        *, invalid_keys: bool = False, blocked: bool = False, tag: str = "激光",
        title: str = "基于熔池辐射信号的原位致密度预测方法",
    ):
        """`title=""` 表示模型不给标题（用于验证 service 层的兜底措辞）。"""
        captured: dict = {}

        def _stub(*, system, user, client=None, temperature=0.2, max_tokens=3000):  # noqa: ANN001, ANN202
            captured["system"] = system
            captured["user"] = user
            keys = sorted(set(re.findall(r"\[(K\d+)\]", user)), key=lambda item: int(item[1:]))
            assert keys, "提示词中必须包含带编号的资料块"
            first = keys[0]
            snippet = _block_text(user, first)[:80]

            payload = {
                "summary": f"结合熔池辐射信号与工艺参数预测致密度（依据 [{first}]）",
                "problem": f"现有工艺窗口依赖试错，缺少原位判据 {snippet} [{first}]",
                "method": (
                    "步骤：1) 在 200—400 W 激光功率、600—1200 mm/s 扫描速度范围内设计正交实验；"
                    "2) 用同轴光电传感器采集熔池辐射信号；3) 以孔隙率为指标建立回归模型；"
                    "4) 用 5 组独立样品验证。"
                ),
                "innovation": f"把辐射信号与致密度直接关联，区别于仅用离线表征的做法 [{first}]",
                "feasibility": "所需设备为常规 LPBF 设备与光电传感器，样品量约 30 件，人力 1—2 人月",
                "resources": "LPBF 设备、同轴光电模块、金相制样与显微 CT",
                "risks": "信号受飞溅干扰，需增加滤波；若模型 R² 低于 0.7 则判定失败",
                "category": "过程监测",
                "tags": [tag, "过程监测"],
                "related_citation_keys": ["K99"] if invalid_keys else [first],
                "self_score": {"novelty": 0.7, "feasibility": 0.8, "impact": 0.6, "compliance": 1.0},
            }
            if blocked:
                payload["method"] = "通过未授权爬取数据并伪造数据来训练模型"
            payload["title"] = title
            return payload, "stub-model"

        monkeypatch.setattr("app.services.ideas.chat_json", _stub)
        return captured

    _install()
    return _install


def _context_pairs() -> list[tuple[str, str]]:
    return [
        ("K1", "激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度。"),
        ("K2", "同轴光电信号可用于监测熔池辐射强度并预测孔隙率。"),
    ]


def _idea_payload(**overrides) -> dict:
    base = {
        "title": "基于熔池辐射信号的原位致密度预测方法",
        "summary": "结合辐射信号与工艺参数预测致密度",
        "problem": "缺少原位判据",
        "method": (
            "步骤：1) 在 200—400 W 激光功率、600—1200 mm/s 扫描速度范围内设计正交实验；"
            "2) 用同轴光电传感器采集熔池辐射信号；3) 以孔隙率为指标建立回归模型；"
            "4) 用 5 组独立样品验证模型泛化能力。"
        ),
        "innovation": "辐射信号与致密度直接关联",
        "feasibility": "设备与样品量可控",
        "resources": "LPBF 设备、光电模块",
        "risks": "飞溅干扰",
        "self_score": {"novelty": 0.7},
    }
    base.update(overrides)
    return base


# --------------------------------------------------------------------------------------
# 评分（确定性、可复核）
# --------------------------------------------------------------------------------------


def test_score_is_deterministic_and_explainable() -> None:
    """同一输入必须得到同一评分，且逐项依据齐全。"""
    payload = _idea_payload()
    related = [{"citation_key": "K1"}]

    first = ideas.score_idea(payload, related_docs=related, context=_context_pairs())
    second = ideas.score_idea(payload, related_docs=related, context=_context_pairs())

    assert (first.novelty, first.feasibility, first.impact, first.compliance, first.total) == (
        second.novelty,
        second.feasibility,
        second.impact,
        second.compliance,
        second.total,
    )
    assert first.reason["weights"] == {
        "novelty": 0.30,
        "feasibility": 0.30,
        "impact": 0.25,
        "compliance": 0.15,
    }
    assert first.reason["novelty"]["most_similar_block"] in {"K1", "K2"}
    assert "total_formula" in first.reason
    assert first.reason["llm_self_score"] == {"novelty": 0.7}


def test_score_novelty_is_low_when_text_matches_context() -> None:
    """内容与资料片段高度重合时，新颖性应显著降低。"""
    context = [("K1", "激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度。")]
    matching = ideas.score_idea(
        _idea_payload(
            title="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            summary="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            problem="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            method="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            innovation="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            feasibility="激光选区熔化中扫描速度与激光功率共同决定熔池形貌与致密度",
            resources="激光选区熔化",
            risks="无",
        ),
        related_docs=[],
        context=context,
    )
    distinct = ideas.score_idea(_idea_payload(), related_docs=[], context=context)

    assert matching.novelty < distinct.novelty
    assert matching.reason["novelty"]["max_overlap"] > 0.5


def test_score_feasibility_checks_are_reported() -> None:
    """可行性由三项检查构成，并在依据中逐项说明。"""
    full = ideas.score_idea(_idea_payload(), related_docs=[{"citation_key": "K1"}], context=_context_pairs())
    assert full.feasibility == 1.0
    assert all(full.reason["feasibility"]["checks"].values())

    thin = ideas.score_idea(
        _idea_payload(method="改进工艺", innovation="更好"), related_docs=[], context=_context_pairs()
    )
    assert thin.feasibility == 0.0
    assert thin.reason["feasibility"]["checks"]["有可溯源引用"] is False


def test_score_impact_counts_domain_keywords() -> None:
    """影响面按领域关键词命中数计分（3 个即满分）。"""
    strong = ideas.score_idea(
        _idea_payload(
            title="激光选区熔化熔池致密度预测",
            summary="增材制造中的激光功率与缺陷控制",
            innovation="工艺参数与缺陷关联",
        ),
        related_docs=[],
        context=_context_pairs(),
    )
    weak = ideas.score_idea(
        _idea_payload(title="通用方法", summary="通用方法", innovation="通用思路"),
        related_docs=[],
        context=_context_pairs(),
    )

    assert strong.impact == 1.0
    assert strong.reason["impact"]["matched_keywords"]
    assert weak.impact < strong.impact


def test_score_compliance_flags_blocked_wording() -> None:
    """命中明显违规表述时合规维度记 0，并在依据中列出命中词。"""
    result = ideas.score_idea(
        _idea_payload(method="通过未授权爬取数据并伪造数据训练模型"),
        related_docs=[],
        context=_context_pairs(),
    )

    assert result.compliance == 0.0
    assert "未授权爬取" in result.reason["compliance"]["hit_terms"]
    assert "不替代人工合规审查" in result.reason["compliance"]["note"]


def test_score_total_follows_configured_weights(monkeypatch) -> None:
    """总分严格按配置权重加权（权重可在 .env 调整）。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "IDEA_WEIGHTS", "1,0,0,0")
    result = ideas.score_idea(
        _idea_payload(method="改进工艺", innovation="更好"),
        related_docs=[{"citation_key": "K1"}],
        context=[("K1", "完全不同的内容描述，与 Idea 无关")],
    )

    assert result.total == result.novelty
    assert result.reason["weights"]["novelty"] == 1.0


# --------------------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------------------


def test_generate_idea_without_model_is_rejected(db, make_user, make_document, small_chunks) -> None:
    """未配置模型：明确拒绝并留下失败记录（不产出编造内容）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    with pytest.raises(ApiError) as excinfo:
        ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "MODEL_NOT_CONFIGURED"

    db.expire_all()
    stored = db.scalars(select(Idea)).all()
    assert len(stored) == 1
    assert stored[0].status == IdeaStatus.archived.value
    assert "LLM_BASE_URL" in (stored[0].error or "")
    assert "idea.generate" in _actions(db)


def test_generate_idea_with_model_produces_scored_traceable_idea(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """正常生成：结构化字段齐全、评分可复核、相关文献带字符区间（可溯源）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    captured = idea_stub()

    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    assert idea.status == IdeaStatus.draft.value
    assert idea.model == "stub-model"
    assert idea.prompt_version == prompts.IDEA_PROMPT_VERSION
    assert idea.generation_ms is not None
    assert idea.title and idea.method and idea.innovation and idea.risks
    # 模型给了 title 就用模型的（ideas.py:359 覆盖），不强行加前缀 ——
    # 「研究方案：xxx」只是模型没给标题时的兜底措辞，见下一条用例。
    assert idea.category == "过程监测"
    assert idea.tags == ["激光", "过程监测"]
    assert idea.tags_text == "|激光|过程监测|"
    assert 0 < idea.score_total <= 1
    assert idea.score_reason["related_docs_source"] == "model_citations"
    assert idea.score_reason["llm_self_score"] == {
        "novelty": 0.7,
        "feasibility": 0.8,
        "impact": 0.6,
        "compliance": 1.0,
    }

    assert idea.related_docs
    related = idea.related_docs[0]
    assert related["document_id"] and related["chunk_id"]
    assert related["char_end"] > related["char_start"]
    assert related["document_title"]
    assert related["snippet"]

    # 提示词硬约束与编号资料块
    assert "只输出 JSON" in captured["system"]
    assert "禁止编造实验数据" in captured["system"]
    assert "[K1]" in captured["user"]

    db.expire_all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "idea.generate")).all()
    assert audits[-1].detail["related_docs_source"] == "model_citations"
    assert audits[-1].result == "success"


def test_generate_idea_falls_back_to_idr_prefixed_title(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """模型没给标题时，用「研究方案：<方向>」兜底 —— 这是改名后用户唯一能看到的前缀处。

    注意：模型给了标题就以模型为准（ideas.py:359 覆盖），不要在这里断言带前缀，
    否则会把「兜底」误当成「强制加前缀」。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea_stub(title="")

    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    assert idea.title.startswith("研究方案")
    assert "激光选区熔化致密度" in idea.title
    # 旧措辞必须彻底消失，防止改名只改了一半
    assert "科研 IDR" not in idea.title
    assert "科研 Idea" not in idea.title


def test_generate_idea_falls_back_when_model_cites_unknown_keys(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """模型引用了不存在的编号时，退回最相关片段并如实标注来源。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea_stub(invalid_keys=True)

    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    assert idea.score_reason["related_docs_source"] == "top_chunks"
    assert idea.related_docs
    assert all(item["citation_key"].startswith("K") for item in idea.related_docs)


def test_generate_idea_records_blocked_wording(db, make_user, make_document, small_chunks, idea_stub) -> None:
    """含明显违规表述时，合规维度记 0 且总分被拉低（可被人工复核出来）。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea_stub(blocked=True)

    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    assert idea.score_compliance == 0.0
    assert idea.score_reason["compliance"]["hit_terms"]
    assert idea.score_total < 1.0


def test_generate_idea_requires_documents(db, make_user) -> None:
    """没有可用文献时给出可操作错误。"""
    user = make_user(email="member@imut.edu.cn")

    with pytest.raises(ApiError) as excinfo:
        ideas.generate_idea(db, actor=user, topic="激光")

    assert excinfo.value.code == "NO_DOCUMENTS"


def test_generate_idea_rejects_topic_without_literature(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """研究方向与文献库无交集时给出明确提示，而不是硬凑。

    2026-12-02 起拒绝发生得更早：原来是「先按时间选文献 → 在选中的文献里检索 →
    检索不到就报 NO_CHUNKS」。改成「先按主题选文献」之后，主题选不出文献时
    直接报 NO_DOCUMENTS —— 同样是如实拒绝，但错误信息更可操作
    （「换个说法、或先导入这个方向的文献」比「没有相关片段」清楚）。
    """
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea_stub()

    with pytest.raises(ApiError) as excinfo:
        ideas.generate_idea(db, actor=user, topic="量子纠缠拓扑绝缘体")

    assert excinfo.value.code == "NO_DOCUMENTS"
    assert "相关" in excinfo.value.message


def test_generate_idea_rejects_foreign_documents(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """不能用他人的私有文献生成 Idea。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    document = make_document(owner=owner, visibility="private")
    idea_stub()

    with pytest.raises(ApiError) as excinfo:
        ideas.generate_idea(db, actor=other, topic="激光", doc_ids=[document.id])

    assert excinfo.value.status_code == 404


# --------------------------------------------------------------------------------------
# 修订
# --------------------------------------------------------------------------------------


def test_update_idea_normalizes_tags(db, make_user, make_document, small_chunks, idea_stub) -> None:
    """人工修订：字段与标签被清洗归一。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    updated = ideas.update_idea(
        db,
        idea=idea,
        actor=user,
        changes={"title": "修订后的标题", "tags": [" 工艺 ", "工艺", "监测"], "category": "工艺优化"},
    )

    assert updated.title == "修订后的标题"
    assert updated.tags == ["工艺", "监测"]
    assert updated.category == "工艺优化"
    assert "idea.update" in _actions(db)


def test_update_idea_rejects_empty_changes(db, make_user, make_document, small_chunks, idea_stub) -> None:
    """没有可改字段时明确报错。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    with pytest.raises(ApiError) as excinfo:
        ideas.update_idea(db, idea=idea, actor=user, changes={})

    assert excinfo.value.code == "NOTHING_TO_UPDATE"


# --------------------------------------------------------------------------------------
# 分类推送（FR3.2）
# --------------------------------------------------------------------------------------


def _make_idea(db, user, *, tags: list[str], category: str | None = "过程监测") -> Idea:
    from app.services.metadata.dedup import tags_to_text

    idea = Idea(
        owner_id=user.id,
        title="测试 Idea",
        tags=tags,
        tags_text=tags_to_text(tags),
        related_docs=[],
        category=category,
    )
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return idea


def test_publish_pushes_only_matching_subscribers(db, make_user) -> None:
    """推送只发给标签或分类匹配、且状态为已审核的订阅者；创建者本人不推送。"""
    owner = make_user(email="owner@imut.edu.cn")
    matched = make_user(email="m1@imut.edu.cn", username="m1")
    by_category = make_user(email="m2@imut.edu.cn", username="m2")
    unmatched = make_user(email="m3@imut.edu.cn", username="m3")
    pending = make_user(email="m4@imut.edu.cn", username="m4", status=UserStatus.pending)

    ideas.update_subscription(db, subscription=ideas.get_or_create_subscription(db, matched), actor=matched, tags=["激光"])
    ideas.update_subscription(
        db, subscription=ideas.get_or_create_subscription(db, by_category), actor=by_category, categories=["过程监测"]
    )
    ideas.update_subscription(db, subscription=ideas.get_or_create_subscription(db, unmatched), actor=unmatched, tags=["材料"])
    ideas.update_subscription(db, subscription=ideas.get_or_create_subscription(db, pending), actor=pending, tags=["激光"])
    ideas.update_subscription(db, subscription=ideas.get_or_create_subscription(db, owner), actor=owner, tags=["激光"])

    idea = _make_idea(db, owner, tags=["激光"])
    idea, pushes = ideas.publish_idea(db, idea=idea, actor=owner)

    recipients = {push.user_id for push in pushes}
    assert recipients == {matched.id, by_category.id}
    # 每个接收者两条记录：站内成功 + 邮件跳过（未配置 SMTP）
    assert len(pushes) == 4
    skipped = [push for push in pushes if push.status == "skipped"]
    assert len(skipped) == 2
    assert all("SMTP" in (push.reason or "") for push in skipped)
    inbox = [push for push in pushes if push.channel == "inbox"]
    assert all(push.status == "success" for push in inbox)
    tag_push = next(push for push in inbox if push.user_id == matched.id)
    assert tag_push.matched_tags == ["激光"]
    category_push = next(push for push in inbox if push.user_id == by_category.id)
    assert category_push.matched_tags == ["分类:过程监测"]
    assert "idea.publish" in _actions(db)


def test_publish_twice_is_rejected(db, make_user) -> None:
    """重复发布应被拒绝。"""
    owner = make_user(email="owner@imut.edu.cn")
    idea = _make_idea(db, owner, tags=["激光"])
    ideas.publish_idea(db, idea=idea, actor=owner)

    with pytest.raises(ApiError) as excinfo:
        ideas.publish_idea(db, idea=idea, actor=owner)

    assert excinfo.value.code == "ALREADY_PUBLISHED"


def test_publish_records_email_failure_when_channel_ready(
    db, make_user, monkeypatch
) -> None:
    """邮件通道可用但发送失败时，逐条记录失败原因（站内仍成功）。"""
    owner = make_user(email="owner@imut.edu.cn")
    subscriber = make_user(email="s1@imut.edu.cn", username="s1")
    ideas.update_subscription(
        db, subscription=ideas.get_or_create_subscription(db, subscriber), actor=subscriber, tags=["激光"]
    )
    monkeypatch.setattr(Settings, "email_channel_ready", property(lambda self: True))
    idea = _make_idea(db, owner, tags=["激光"])

    def failing_sender(to_email: str, subject: str, body: str) -> None:
        raise RuntimeError("SMTP 拒收")

    idea, pushes = ideas.publish_idea(db, idea=idea, actor=owner, email_sender=failing_sender)

    email_push = next(push for push in pushes if push.channel == "email")
    assert email_push.status == "failed"
    assert "SMTP 拒收" in (email_push.reason or "")
    assert any(push.channel == "inbox" and push.status == "success" for push in pushes)


# --------------------------------------------------------------------------------------
# 反馈闭环（FR3.3）
# --------------------------------------------------------------------------------------


def test_feedback_updates_counters(db, make_user, make_document, small_chunks, idea_stub) -> None:
    """收藏/评分/评论写入后聚合计数与均值同步更新。"""
    owner = make_user(email="owner@imut.edu.cn")
    reader = make_user(email="reader@imut.edu.cn", username="reader")
    make_document(owner=owner)
    idea = ideas.generate_idea(db, actor=owner, topic="激光选区熔化致密度")
    ideas.publish_idea(db, idea=idea, actor=owner)

    ideas.upsert_feedback(db, idea=idea, actor=reader, is_favorite=True, rating=4, comment="方向可行")
    db.refresh(idea)

    assert idea.favorites_count == 1
    assert idea.comments_count == 1
    assert idea.rating_count == 1
    assert idea.rating_avg == 4.0


def test_feedback_upsert_keeps_one_row_per_user(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """同一用户重复反馈只更新同一条记录。"""
    owner = make_user(email="owner@imut.edu.cn")
    reader = make_user(email="reader@imut.edu.cn", username="reader")
    make_document(owner=owner)
    idea = ideas.generate_idea(db, actor=owner, topic="激光选区熔化致密度")
    ideas.publish_idea(db, idea=idea, actor=owner)

    ideas.upsert_feedback(db, idea=idea, actor=reader, is_favorite=True)
    ideas.upsert_feedback(db, idea=idea, actor=reader, rating=5)

    rows = db.scalars(select(IdeaFeedback).where(IdeaFeedback.user_id == reader.id)).all()
    assert len(rows) == 1
    assert rows[0].is_favorite is True
    assert rows[0].rating == 5
    db.refresh(idea)
    assert idea.rating_avg == 5.0


def test_feedback_rejects_rating_out_of_range(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """评分必须在 1—5 之间。"""
    owner = make_user(email="owner@imut.edu.cn")
    make_document(owner=owner)
    idea = ideas.generate_idea(db, actor=owner, topic="激光选区熔化致密度")

    with pytest.raises(ApiError) as excinfo:
        ideas.upsert_feedback(db, idea=idea, actor=owner, rating=6)

    assert excinfo.value.code == "INVALID_RATING"


def test_feedback_on_invisible_idea_is_rejected(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """他人草稿不可评论。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    make_document(owner=owner)
    idea = ideas.generate_idea(db, actor=owner, topic="激光选区熔化致密度")

    with pytest.raises(ApiError) as excinfo:
        ideas.upsert_feedback(db, idea=idea, actor=other, comment="不该看到")

    assert excinfo.value.status_code == 404


def test_feedback_stats_uses_human_feedback_only(db, make_user, make_document, small_chunks, idea_stub) -> None:
    """统计口径：被收藏或人工评分均值 ≥3.5 记为「可用」，不含模型自评。"""
    owner = make_user(email="owner@imut.edu.cn")
    reader = make_user(email="reader@imut.edu.cn", username="reader")
    make_document(owner=owner)
    first = ideas.generate_idea(db, actor=owner, topic="激光选区熔化致密度")
    second = ideas.generate_idea(db, actor=owner, topic="熔池辐射 监测")
    ideas.publish_idea(db, idea=first, actor=owner)
    ideas.upsert_feedback(db, idea=first, actor=reader, rating=4)

    stats = ideas.feedback_stats(db, owner_id=owner.id)

    assert stats["total"] == 2
    assert stats["published"] == 1
    assert stats["useful"] == 1
    assert stats["useful_rate"] == 0.5
    assert stats["rating_avg"] == 4.0
    assert "不含模型自评" in stats["note"]
    assert second.id is not None


# --------------------------------------------------------------------------------------
# 导出（FR3.4）
# --------------------------------------------------------------------------------------


def test_export_markdown_contains_scores_and_traceable_citations(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """Markdown 导出含评分依据与带字符区间的引用。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")
    ideas.upsert_feedback(db, idea=idea, actor=user, is_favorite=True, rating=5, comment="值得做")
    feedbacks = list(db.scalars(select(IdeaFeedback).where(IdeaFeedback.idea_id == idea.id)).all())

    markdown = ideas.render_idea_markdown(idea, feedbacks)

    assert idea.title in markdown
    assert "## 方法路线" in markdown
    assert "## 评分依据" in markdown
    assert "字符区间" in markdown
    assert "模型自评（仅作对照）" in markdown
    assert "## 人工反馈" in markdown
    assert "值得做" in markdown


def test_export_json_payload_serializable(
    db, make_user, make_document, small_chunks, idea_stub
) -> None:
    """JSON 导出可序列化（含反馈）。"""
    from app.schemas.idea import IdeaPublic

    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)
    idea = ideas.generate_idea(db, actor=user, topic="激光选区熔化致密度")

    payload = IdeaPublic.model_validate(idea).model_dump(mode="json")
    payload["feedbacks"] = []

    assert json.dumps(payload, ensure_ascii=False)
    assert payload["score_total"] == idea.score_total


# --------------------------------------------------------------------------------------
# 接口层
# --------------------------------------------------------------------------------------


def test_api_generate_without_model_returns_422(client, make_user, bearer, make_document) -> None:
    """接口层：未配置模型返回 422 与可操作提示。"""
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    resp = client.post(IDEAS, headers=bearer(user), json={"topic": "激光选区熔化致密度"})

    assert resp.status_code == 422
    assert resp.json()["code"] == "MODEL_NOT_CONFIGURED"


def test_api_generate_list_detail_and_visibility(
    client, db, make_user, bearer, make_document, small_chunks, idea_stub
) -> None:
    """接口层：生成 → 列表 → 详情 → 可见性（草稿不可见、发布后可见、访客不可见）。"""
    owner = make_user(email="owner@imut.edu.cn", full_name="张同学")
    member = make_user(email="member@imut.edu.cn", username="member")
    guest = make_user(email="guest@imut.edu.cn", username="guest", role=UserRole.guest)
    make_document(owner=owner)
    idea_stub()

    created = client.post(
        IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度", "max_chunks": 6}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "draft"
    assert body["owner_display_name"] == "张同学"
    assert body["prompt_version"] == prompts.IDEA_PROMPT_VERSION
    assert body["related_docs"] and body["related_docs"][0]["char_end"] > 0
    assert body["score_reason"]["total_formula"]

    assert client.get(f"{IDEAS}/{body['id']}", headers=bearer(member)).status_code == 404
    assert client.get(IDEAS, headers=bearer(member)).json()["total"] == 0

    published = client.post(f"{IDEAS}/{body['id']}/publish", headers=bearer(owner))
    assert published.status_code == 200
    assert published.json()["idea"]["status"] == "published"

    assert client.get(f"{IDEAS}/{body['id']}", headers=bearer(member)).status_code == 200
    assert client.get(IDEAS, headers=bearer(member)).json()["total"] == 1
    # 访客不参与推送，也看不到已发布 Idea
    assert client.get(f"{IDEAS}/{body['id']}", headers=bearer(guest)).status_code == 404

    listing = client.get(f"{IDEAS}?mine=true&min_score=0", headers=bearer(owner)).json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == body["id"]


def test_api_update_by_other_user_is_denied(client, db, make_user, bearer, make_document, small_chunks, idea_stub) -> None:
    """他人不能修改 Idea，越权留痕。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    make_document(owner=owner)
    idea_stub()
    idea = client.post(IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()
    client.post(f"{IDEAS}/{idea['id']}/publish", headers=bearer(owner))

    resp = client.patch(f"{IDEAS}/{idea['id']}", headers=bearer(other), json={"title": "被改了"})

    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"
    assert "permission.denied" in _actions(db)


def test_api_feedback_and_export(
    client, make_user, bearer, make_document, small_chunks, idea_stub
) -> None:
    """接口层：收藏+评论+评分 → 反馈列表 → 导出 Markdown/JSON。"""
    owner = make_user(email="owner@imut.edu.cn")
    reader = make_user(email="reader@imut.edu.cn", username="reader")
    make_document(owner=owner)
    idea_stub()
    idea = client.post(IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()
    client.post(f"{IDEAS}/{idea['id']}/publish", headers=bearer(owner))

    feedback = client.post(
        f"{IDEAS}/{idea['id']}/feedback",
        headers=bearer(reader),
        json={"is_favorite": True, "rating": 5, "comment": "有工程价值"},
    )
    assert feedback.status_code == 200
    assert feedback.json()["rating"] == 5
    assert feedback.json()["user_display_name"] == "测试成员"

    assert client.post(
        f"{IDEAS}/{idea['id']}/feedback", headers=bearer(reader), json={"rating": 6}
    ).status_code == 422
    assert client.post(
        f"{IDEAS}/{idea['id']}/feedback", headers=bearer(reader), json={}
    ).status_code == 422

    feedbacks = client.get(f"{IDEAS}/{idea['id']}/feedbacks", headers=bearer(owner)).json()
    assert len(feedbacks) == 1
    assert feedbacks[0]["comment"] == "有工程价值"

    markdown = client.get(f"{IDEAS}/{idea['id']}/export?format=markdown", headers=bearer(owner))
    assert markdown.status_code == 200
    assert markdown.headers["content-type"].startswith("text/markdown")
    assert "attachment" in markdown.headers["content-disposition"]
    assert "评分依据" in markdown.text

    as_json = client.get(f"{IDEAS}/{idea['id']}/export?format=json", headers=bearer(owner))
    assert as_json.status_code == 200
    assert as_json.json()["feedbacks"][0]["rating"] == 5


def test_api_favorites_filter_and_stats(client, make_user, bearer, make_document, small_chunks, idea_stub) -> None:
    """接口层：收藏筛选与统计接口。"""
    owner = make_user(email="owner@imut.edu.cn")
    make_document(owner=owner)
    idea_stub()
    first = client.post(IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()
    client.post(IDEAS, headers=bearer(owner), json={"topic": "熔池辐射 监测"}).json()
    client.post(f"{IDEAS}/{first['id']}/publish", headers=bearer(owner))
    client.post(f"{IDEAS}/{first['id']}/feedback", headers=bearer(owner), json={"is_favorite": True, "rating": 4})

    favorites = client.get(f"{IDEAS}?favorites=true", headers=bearer(owner)).json()
    assert favorites["total"] == 1
    assert favorites["items"][0]["id"] == first["id"]

    stats = client.get(f"{IDEAS}/stats?scope=mine", headers=bearer(owner)).json()
    assert stats["total"] == 2
    assert stats["published"] == 1
    assert stats["useful"] == 1

    assert client.get(f"{IDEAS}/stats?scope=all", headers=bearer(owner)).status_code == 403


def test_api_subscription_get_and_update(client, db, make_user, bearer) -> None:
    """接口层：订阅偏好读取与更新（推送的依据）。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)

    initial = client.get(f"{IDEAS}/subscription", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["tags"] == []
    assert initial.json()["enabled"] is True

    updated = client.patch(
        f"{IDEAS}/subscription",
        headers=headers,
        json={"tags": [" 激光 ", "激光", "过程监测"], "categories": ["工艺优化"], "enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["tags"] == ["激光", "过程监测"]
    assert updated.json()["categories"] == ["工艺优化"]
    assert updated.json()["enabled"] is False
    assert "idea.subscription" in _actions(db)


def test_api_ideas_require_authentication(client) -> None:
    """未登录不得访问 Idea 接口。"""
    assert client.get(IDEAS).status_code == 401
    assert client.post(IDEAS, json={"topic": "激光"}).status_code == 401
    assert client.get(f"{IDEAS}/subscription").status_code == 401


# ---------------- 删除（2026-11-22 功能测试补：原来只有生成/修订/发布，删不掉） ----------------


def test_api_delete_removes_idea_and_children(
    client, db, make_user, bearer, make_document, small_chunks, idea_stub
) -> None:
    """删 Idea 时反馈与推送记录一并清掉，不留孤儿行。

    外键在 SQLite 上不自动级联（`PRAGMA foreign_keys` 默认关闭，模型也没配
    relationship cascade），不显式清理的话反馈统计会继续计入一个已不存在的 Idea。
    """
    owner = make_user(email="owner@imut.edu.cn")
    reader = make_user(email="reader@imut.edu.cn", username="reader")
    make_document(owner=owner)
    idea_stub()
    idea = client.post(IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()
    client.post(f"{IDEAS}/{idea['id']}/publish", headers=bearer(owner))
    client.post(f"{IDEAS}/{idea['id']}/feedback", headers=bearer(reader), json={"is_favorite": True, "rating": 4})

    # HTTP 响应里是字符串，而 Uuid 列在 SQLite 上要 UUID 对象（传 str 会报 'str' has no 'hex'）
    idea_id = uuid.UUID(idea["id"])
    assert db.scalars(select(IdeaFeedback).where(IdeaFeedback.idea_id == idea_id)).first()

    # 没有订阅者时 publish 不会产生推送记录，这里直接造一条 ——
    # 要测的是「删 Idea 时把 idea_pushes 一起清掉」，不是发布链路
    db.add(
        IdeaPush(
            idea_id=idea_id,
            user_id=reader.id,
            channel="email",
            status="skipped",
            matched_tags=[],
        )
    )
    db.commit()
    assert db.scalars(select(IdeaPush).where(IdeaPush.idea_id == idea_id)).first()

    resp = client.delete(f"{IDEAS}/{idea['id']}", headers=bearer(owner))

    assert resp.status_code == 204
    assert db.get(Idea, idea_id) is None
    assert db.scalars(select(IdeaFeedback).where(IdeaFeedback.idea_id == idea_id)).first() is None
    assert db.scalars(select(IdeaPush).where(IdeaPush.idea_id == idea_id)).first() is None
    assert "idea.delete" in _actions(db)
    assert client.get(f"{IDEAS}/{idea['id']}", headers=bearer(owner)).status_code == 404


def test_api_delete_by_other_user_is_denied(
    client, db, make_user, bearer, make_document, small_chunks, idea_stub
) -> None:
    """他人不能删，越权留痕（与修订同一套判据）。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    make_document(owner=owner)
    idea_stub()
    idea = client.post(IDEAS, headers=bearer(owner), json={"topic": "激光选区熔化致密度"}).json()
    client.post(f"{IDEAS}/{idea['id']}/publish", headers=bearer(owner))

    resp = client.delete(f"{IDEAS}/{idea['id']}", headers=bearer(other))

    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"
    assert db.get(Idea, uuid.UUID(idea["id"])) is not None
    assert "permission.denied" in _actions(db)
