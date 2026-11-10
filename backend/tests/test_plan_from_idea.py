"""Idea → 实验方案草稿（C-3）的用例。

核心断言：**不编造参数组合**。方案里 combinations 必须为空，
missing 必须明确告诉用户还差什么。
"""

from __future__ import annotations

import pytest

from app.core.errors import ApiError
from app.models.idea import Idea
from app.services import plan_from_idea


def _make_idea(db, owner, *, related_docs=None, **kwargs) -> Idea:
    defaults = {
        "title": "扫描速度梯度调控致密度",
        "problem": "高速扫描导致球化",
        "method": "设计 5 组扫描速度梯度实验（400/600/800/1000/1200 mm/s），测量致密度",
        "innovation": "把速度梯度与熔池监测联动",
        "resources": "需要 LPBF 设备与阿基米德法密度测量",
        "risks": "高速组可能全部球化",
        "related_docs": related_docs or [],
    }
    defaults.update(kwargs)
    idea = Idea(owner_id=owner.id, **defaults)
    db.add(idea)
    db.commit()
    db.refresh(idea)
    return idea


def test_creates_draft_without_combinations(db, make_user):
    """关键：参数组合必须留空，不能编造。"""
    user = make_user(email="i2p-basic@example.com")
    idea = _make_idea(db, user)

    plan, missing = plan_from_idea.plan_from_idea(
        db, user=user, idea_id=idea.id, target_property="致密度"
    )

    assert plan.target_property == "致密度"
    assert plan.combinations == []
    assert any("参数组合" in item for item in missing)


def test_evidence_keeps_only_anchored_citations(db, make_user):
    """没有 chunk 锚点的引用不算证据，否则会给"有支撑"的错觉。"""
    user = make_user(email="i2p-evidence@example.com")
    idea = _make_idea(
        db,
        user,
        related_docs=[
            {"document_id": "d1", "document_title": "有锚点", "chunk_id": "c1", "chunk_index": 2},
            {"document_id": "d2", "document_title": "无锚点"},
        ],
    )

    plan, missing = plan_from_idea.plan_from_idea(
        db, user=user, idea_id=idea.id, target_property="致密度"
    )

    assert len(plan.evidence) == 1
    assert plan.evidence[0]["document_title"] == "有锚点"
    assert plan.support_count == 1


def test_caveats_carry_method_and_risks(db, make_user):
    """方法/资源/风险要搬进方案，执行时最该被提醒。"""
    user = make_user(email="i2p-caveats@example.com")
    idea = _make_idea(db, user)

    plan, _missing = plan_from_idea.plan_from_idea(
        db, user=user, idea_id=idea.id, target_property="致密度"
    )

    assert "方法要点" in plan.caveats
    assert "资源前提" in plan.caveats
    assert "已知风险" in plan.caveats
    assert idea.title in plan.caveats


def test_missing_lists_target_value(db, make_user):
    user = make_user(email="i2p-missing@example.com")
    idea = _make_idea(db, user)

    _plan, missing = plan_from_idea.plan_from_idea(
        db, user=user, idea_id=idea.id, target_property="致密度"
    )

    assert any("目标数值" in item for item in missing)


def test_empty_target_property_rejected(db, make_user):
    user = make_user(email="i2p-empty@example.com")
    idea = _make_idea(db, user)

    with pytest.raises(ApiError) as exc:
        plan_from_idea.plan_from_idea(
            db, user=user, idea_id=idea.id, target_property="   "
        )
    assert exc.value.status_code == 422


def test_invalid_direction_rejected(db, make_user):
    user = make_user(email="i2p-dir@example.com")
    idea = _make_idea(db, user)

    with pytest.raises(ApiError) as exc:
        plan_from_idea.plan_from_idea(
            db,
            user=user,
            idea_id=idea.id,
            target_property="致密度",
            target_direction="随便",
        )
    assert exc.value.status_code == 422


def test_other_users_idea_is_404(db, make_user):
    owner = make_user(email="i2p-owner@example.com")
    intruder = make_user(email="i2p-intruder@example.com")
    idea = _make_idea(db, owner)

    with pytest.raises(ApiError) as exc:
        plan_from_idea.plan_from_idea(
            db, user=intruder, idea_id=idea.id, target_property="致密度"
        )
    assert exc.value.status_code == 404


def test_confidence_not_higher_than_idea_feasibility(db, make_user):
    """从 Idea 转过来不应"越转越可信"。"""
    user = make_user(email="i2p-conf@example.com")
    idea = _make_idea(db, user, score_feasibility=0.2)

    plan, _missing = plan_from_idea.plan_from_idea(
        db, user=user, idea_id=idea.id, target_property="致密度"
    )
    assert plan.confidence <= 0.2
