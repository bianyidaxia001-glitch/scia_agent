"""差距分析与建议（菜单 #6 底部）。

这个功能最容易变成「一本正经地胡说八道」，所以重点钉四件事：
1. 文献里没有可比数值时**不能调用大模型**，要直接说明原因；
2. 模型编出没给过的指标时必须丢弃；
3. 置信度必须归一到 high/medium/low，认不出按 low（宁保守不夸大）；
4. 每条 caveats 必须提示「文献值自动抽取、需核对」，不能假装权威。
"""

from __future__ import annotations

import pytest

from app.services import experiment_advice
from app.services.llm_json import LLMJsonError


def _make_record(client, bearer, user, metrics, title="建议测试", conditions=None):
    r = client.post(
        "/api/v1/experiment-records",
        json={
            "title": title,
            "status": "finished",
            "conditions": conditions or {"激光功率": "200 W"},
            "metrics": metrics,
        },
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _fake_extract_metrics(monkeypatch, items):
    """让文献侧抽取返回指定数值。"""
    def _fake(chunks):  # noqa: ANN001
        return items

    monkeypatch.setattr(
        experiment_advice.experiment_compare.extract, "extract_metrics", _fake
    )


def _stub_llm(monkeypatch, *, summary="整体结论", items=None):
    captured: dict[str, object] = {}

    def _fake(*, instruction, payload, schema, **kwargs):  # noqa: ANN001
        captured["payload"] = payload
        captured["instruction"] = instruction
        return {"summary": summary, "items": items or []}, "stub-model"

    monkeypatch.setattr(experiment_advice, "extract_structured", _fake)
    return captured


# --------------------------------------------------------------------------
# 原则 1：没有对比数据不调模型
# --------------------------------------------------------------------------


def test_no_literature_data_skips_llm_entirely(client, make_user, bearer, monkeypatch) -> None:
    """文献里抽不到数值时，一次模型调用都不该发生。

    否则会生成「建议多尝试不同参数」这类正确但无用的废话，
    还会白烧额度——这正是这个功能最容易滑向的失败模式。
    """
    user = make_user(email="adv1@imut.edu.cn")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    calls = {"n": 0}

    def _should_not_be_called(**kwargs):  # noqa: ANN003
        calls["n"] += 1
        return {"summary": "不该出现", "items": []}, "stub"

    monkeypatch.setattr(experiment_advice, "extract_structured", _should_not_be_called)
    _fake_extract_metrics(monkeypatch, [])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={"document_ids": []},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["skipped"] is True
    assert body["items"] == []
    assert calls["n"] == 0, "无可比数据时不应该调用大模型"
    assert "没有找到" in body["summary"]


def test_no_numeric_metrics_skips(client, make_user, bearer, monkeypatch) -> None:
    """实验没有数值指标时同样不调模型。"""
    user = make_user(email="adv2@imut.edu.cn")
    rec = _make_record(
        client, bearer, user, [{"name": "表面状态", "value": "良好", "unit": None}]
    )

    calls = {"n": 0}
    monkeypatch.setattr(
        experiment_advice,
        "extract_structured",
        lambda **kw: (calls.__setitem__("n", calls["n"] + 1), {"summary": "", "items": []})[1],
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    assert r.json()["skipped"] is True
    assert calls["n"] == 0


# --------------------------------------------------------------------------
# 原则 2：模型不能编指标
# --------------------------------------------------------------------------


def test_items_with_unknown_metric_are_dropped(
    client, make_user, bearer, make_document, monkeypatch
) -> None:
    """模型给出 payload 里没有的指标 → 丢弃，不能出现在结果里。"""
    from app.services.extract import ExtractedMetric

    user = make_user(email="adv3@imut.edu.cn")
    make_document(owner=user, title="致密度文献")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}])

    _fake_extract_metrics(
        monkeypatch,
        [
            ExtractedMetric(
                metric="相对密度",
                matched_term="relative density",
                value=99.5,
                unit="%",
                chunk_id="c1",
                chunk_index=0,
                quote="relative density reached 99.5 percent",
            )
        ],
    )
    _stub_llm(
        monkeypatch,
        items=[
            {"metric": "相对密度", "gap_analysis": "差 1.0 %", "suggestion": "提高能量密度", "confidence": "high"},
            {"metric": "硬度", "gap_analysis": "编的", "suggestion": "编的", "confidence": "high"},
        ],
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    metrics = [i["metric"] for i in body["items"]]
    assert metrics == ["相对密度"]
    assert "硬度" not in metrics


def test_empty_gap_or_suggestion_is_dropped(
    client, make_user, bearer, make_document, monkeypatch
) -> None:
    """缺字段的建议直接丢，不能渲染成空白卡片。"""
    from app.services.extract import ExtractedMetric

    user = make_user(email="adv4@imut.edu.cn")
    make_document(owner=user, title="文献")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}])

    _fake_extract_metrics(
        monkeypatch,
        [
            ExtractedMetric(
                metric="相对密度", matched_term="relative density", value=99.5,
                unit="%", chunk_id="c1", chunk_index=0, quote="99.5 percent",
            )
        ],
    )
    _stub_llm(
        monkeypatch,
        items=[
            {"metric": "相对密度", "gap_analysis": "", "suggestion": "提高功率"},
            {"metric": "相对密度", "gap_analysis": "有分析", "suggestion": ""},
        ],
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    assert r.json()["items"] == []


# --------------------------------------------------------------------------
# 原则 3：置信度归一
# --------------------------------------------------------------------------


def test_confidence_aliases_normalized() -> None:
    assert experiment_advice._norm_confidence("high") == "high"
    assert experiment_advice._norm_confidence("HIGH") == "high"
    assert experiment_advice._norm_confidence("中") == "medium"
    assert experiment_advice._norm_confidence("低") == "low"


def test_unknown_confidence_falls_back_to_low() -> None:
    """认不出的置信度按 low 处理——宁可不夸大。"""
    assert experiment_advice._norm_confidence("很确定") == "low"
    assert experiment_advice._norm_confidence(None) == "low"
    assert experiment_advice._norm_confidence(0.9) == "low"


# --------------------------------------------------------------------------
# 原则 4：caveats 必须提示需核对
# --------------------------------------------------------------------------


def test_caveats_always_warn_about_extraction(
    client, make_user, bearer, make_document, monkeypatch
) -> None:
    from app.services.extract import ExtractedMetric

    user = make_user(email="adv5@imut.edu.cn")
    make_document(owner=user, title="文献")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}])

    _fake_extract_metrics(
        monkeypatch,
        [
            ExtractedMetric(
                metric="相对密度", matched_term="relative density", value=99.5,
                unit="%", chunk_id="c1", chunk_index=0, quote="99.5 percent",
            )
        ],
    )
    _stub_llm(
        monkeypatch,
        items=[{"metric": "相对密度", "gap_analysis": "差 1.0 %", "suggestion": "提高功率", "confidence": "medium"}],
    )

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 200, r.text
    caveats = " ".join(r.json()["caveats"])
    assert "自动抽取" in caveats
    assert "核对" in caveats


# --------------------------------------------------------------------------
# 其它
# --------------------------------------------------------------------------


def test_requires_login(client, make_user, bearer) -> None:
    user = make_user(email="adv6@imut.edu.cn")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(f"/api/v1/experiment-records/{rec['id']}/advice", json={})
    assert r.status_code == 401


def test_other_users_record_returns_404(client, make_user, bearer) -> None:
    owner = make_user(email="adv7-owner@imut.edu.cn")
    other = make_user(email="adv7-other@imut.edu.cn")
    rec = _make_record(client, bearer, owner, [{"name": "致密度", "value": 99.2, "unit": "%"}])

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(other),
    )
    assert r.status_code == 404


def test_llm_not_configured_returns_503(
    client, make_user, bearer, make_document, monkeypatch
) -> None:
    """模型未配置时给 503 + 可读提示，不是 500。"""
    from app.services.extract import ExtractedMetric

    user = make_user(email="adv8@imut.edu.cn")
    make_document(owner=user, title="文献")
    rec = _make_record(client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}])

    _fake_extract_metrics(
        monkeypatch,
        [
            ExtractedMetric(
                metric="相对密度", matched_term="relative density", value=99.5,
                unit="%", chunk_id="c1", chunk_index=0, quote="99.5 percent",
            )
        ],
    )

    def _raise(**kwargs):  # noqa: ANN003
        raise LLMJsonError("未配置", kind="not_configured")

    monkeypatch.setattr(experiment_advice, "extract_structured", _raise)

    r = client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    assert r.status_code == 503
    assert "未配置" in r.text or "配置" in r.text


def test_payload_carries_real_numbers(
    client, make_user, bearer, make_document, monkeypatch
) -> None:
    """传给模型的 payload 必须带真实数值，否则建议只能是空话。"""
    from app.services.extract import ExtractedMetric

    user = make_user(email="adv9@imut.edu.cn")
    make_document(owner=user, title="文献")
    rec = _make_record(
        client, bearer, user, [{"name": "致密度", "value": 98.5, "unit": "%"}]
    )

    _fake_extract_metrics(
        monkeypatch,
        [
            ExtractedMetric(
                metric="相对密度", matched_term="relative density", value=99.5,
                unit="%", chunk_id="c1", chunk_index=0,
                quote="relative density reached 99.5 percent",
            )
        ],
    )
    captured = _stub_llm(monkeypatch, items=[])

    client.post(
        f"/api/v1/experiment-records/{rec['id']}/advice",
        json={},
        headers=bearer(user),
    )

    gap_rows = captured["payload"]["gap_rows"]  # type: ignore[index]
    assert len(gap_rows) == 1
    row = gap_rows[0]
    assert row["metric"] == "相对密度"
    assert "98.5" in row["mine"]
    assert "99.5" in row["literature_best"]
    assert "99.5" in row["literature_quotes"][0]["quote"]
