"""实验 Agent 的单元测试。

只测**不依赖大模型与图谱数据**的分支：认不出目标性能时必须停下来要参数，
而不是随手挑一个性能开始推荐（这条是「不编造结果」的底线）。
"""

from __future__ import annotations

from app.services.agents import registry, tools


def test_experiment_agent_is_registered():
    spec = registry.AGENT_MAP["experiment"]
    assert spec.name == "实验 Agent"
    assert spec.handler is tools.run_experiment


def test_unknown_target_returns_candidates(db, make_user):
    """任务里没有可识别的性能指标时，返回 need_target + 候选清单，不落任何方案。"""
    user = make_user()

    result = tools.run_experiment(
        db, actor=user, task="帮我看看这个方向还能怎么深入", params={}, context={}
    )

    assert result["need_target"] is True
    assert result["candidates"], "应该给出可选性能清单"
    assert "plan_id" not in result


def test_idea_title_infers_target_property():
    """上一步创新点里带目标性能时能被认出来（纯字符串识别，不碰图谱）。"""
    name, candidates = tools._infer_target_property("提升抗拉强度的扫描策略优化")

    assert name == "抗拉强度"
    assert candidates == []


def test_unknown_task_offers_candidates():
    """认不出时给出候选清单，让人自己选，而不是随便挑一个。"""
    name, candidates = tools._infer_target_property("帮我看看这个方向还能怎么深入")

    assert name is None
    assert "抗拉强度" in candidates
