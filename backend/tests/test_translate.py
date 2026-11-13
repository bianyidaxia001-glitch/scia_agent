"""A04 文献辅助处理三接口（翻译 / 总结 / 关键词）的接口测试。

覆盖点：
- 未登录必须 401
- 登录后能拿到对应字段
- 别人的文献必须 404（不能泄露存在性）
- 文献没有摘要时返回 400 NO_CONTENT
- 大模型调用一律桩掉，不真发请求

注意：统一用 conftest 的 client fixture（带测试库覆盖），
不要用模块级 TestClient(app)，那会连到真实数据库。
"""

from __future__ import annotations

import uuid
from typing import Any


def _stub_llm(monkeypatch, fixed: dict[str, Any]) -> None:
    """把 translate 模块的 extract_structured 换成桩，返回固定结构。"""

    def fake_extract_structured(*, instruction, payload, schema, **kwargs):
        return fixed, "stub-model"

    monkeypatch.setattr("app.services.translate.extract_structured", fake_extract_structured)


# ---------------- 鉴权 ----------------


def test_translate_text_requires_login(client):
    resp = client.post("/api/v1/translate/text", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


def test_summarize_requires_login(client):
    resp = client.post("/api/v1/translate/summary", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


def test_keywords_requires_login(client):
    resp = client.post("/api/v1/translate/keywords", json={"document_id": str(uuid.uuid4())})
    assert resp.status_code == 401


# ---------------- 正常返回 ----------------


def test_translate_text_returns_translation(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t1@imut.edu.cn")
    doc = make_document(owner=user, abstract="Laser powder bed fusion of Ti-6Al-4V was studied.")
    _stub_llm(monkeypatch, {"translation": "本文研究了 Ti-6Al-4V 的激光粉末床熔融工艺。"})

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "translation" in resp.json()
    assert len(resp.json()["translation"]) > 0


def test_summarize_returns_summary(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t2@imut.edu.cn")
    doc = make_document(owner=user, abstract="Selective laser melting process optimisation.")
    _stub_llm(monkeypatch, {"summary": "本文优化了选区激光熔化的工艺参数。"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "summary" in resp.json()
    assert len(resp.json()["summary"]) > 5


def test_keywords_returns_list(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="t3@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing of aluminium alloys.")
    _stub_llm(monkeypatch, {"keywords": ["增材制造", "铝合金", "工艺参数"]})

    resp = client.post(
        "/api/v1/translate/keywords",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    keywords = resp.json()["keywords"]
    assert isinstance(keywords, list)
    assert 1 <= len(keywords) <= 8


# ---------------- 越权与异常 ----------------


def test_summarize_others_document_returns_404(
    client, make_user, bearer, make_document, monkeypatch
):
    """别人的文献必须 404，不能是 403（避免泄露「这篇存在」）。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn")
    doc = make_document(owner=owner)
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(other),
    )

    assert resp.status_code == 404


def test_summarize_without_abstract_returns_400(
    client, make_user, bearer, make_document, monkeypatch
):
    """文献没有摘要时要给明确错误码，不能让模型拿到空串。

    注意：传 "" 会被 conftest 的默认值兜底成样例段落，所以这里用纯空白。
    """
    user = make_user(email="t4@imut.edu.cn")
    doc = make_document(owner=user, abstract="   ")
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "NO_CONTENT"


def test_summarize_unknown_document_returns_404(client, make_user, bearer, monkeypatch):
    user = make_user(email="t5@imut.edu.cn")
    _stub_llm(monkeypatch, {"summary": "不该出现"})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(uuid.uuid4())},
        headers=bearer(user),
    )

    assert resp.status_code == 404


# ---------------- 翻译方向（中英双向） ----------------


def _capture_instruction(monkeypatch) -> dict[str, Any]:
    """把传给模型的 instruction 抓下来，用于断言方向真的变了。

    只断言「返回了 translation」是不够的：不管方向对不对，桩都返回同一段文字。
    真正要验证的是「发给模型的指令」有没有切换。
    """
    captured: dict[str, Any] = {}

    def fake_extract_structured(*, instruction, payload, schema, **kwargs):
        captured["instruction"] = instruction
        captured["payload"] = payload
        return {"translation": "stub"}, "stub-model"

    monkeypatch.setattr("app.services.translate.extract_structured", fake_extract_structured)
    return captured


def test_translate_defaults_to_en2zh(client, make_user, bearer, make_document, monkeypatch):
    """不传 direction 时走英译中，保证老调用不坏。"""
    user = make_user(email="d1@imut.edu.cn")
    doc = make_document(owner=user, abstract="Laser powder bed fusion was studied.")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id)},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "中文" in captured["instruction"], "默认方向应当是英译中"


def test_translate_zh2en_uses_english_instruction(
    client, make_user, bearer, make_document, monkeypatch
):
    user = make_user(email="d2@imut.edu.cn")
    doc = make_document(owner=user, abstract="本文研究了激光粉末床熔融工艺。")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "zh2en"},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    instruction = captured["instruction"]
    assert "English" in instruction, "中译英的指令必须要求输出英文"
    assert "中文" not in instruction, "中译英的指令不应再说译成中文"


def test_translate_explicit_en2zh(client, make_user, bearer, make_document, monkeypatch):
    user = make_user(email="d3@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing study.")
    captured = _capture_instruction(monkeypatch)

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "en2zh"},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "中文" in captured["instruction"]


def test_translate_invalid_direction_returns_400(
    client, make_user, bearer, make_document, monkeypatch
):
    """非法方向必须明确报错，不能悄悄退回默认方向。

    静默降级的表现是「点翻译成英文，回来还是中文」，用户会以为模型坏了。
    """
    user = make_user(email="d4@imut.edu.cn")
    doc = make_document(owner=user, abstract="Some abstract text.")
    _stub_llm(monkeypatch, {"translation": "不该出现"})

    resp = client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "fr2de"},
        headers=bearer(user),
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_DIRECTION"


def test_translate_invalid_direction_does_not_call_model(
    client, make_user, bearer, make_document, monkeypatch
):
    """方向非法时不该浪费一次模型调用（先校验再取正文也不必，但绝不能调模型）。"""
    user = make_user(email="d5@imut.edu.cn")
    doc = make_document(owner=user, abstract="Some abstract text.")
    called = {"n": 0}

    def fake(*, instruction, payload, schema, **kwargs):
        called["n"] += 1
        return {"translation": "x"}, "m"

    monkeypatch.setattr("app.services.translate.extract_structured", fake)

    client.post(
        "/api/v1/translate/text",
        json={"document_id": str(doc.id), "direction": "bad"},
        headers=bearer(user),
    )

    assert called["n"] == 0, "方向非法时不应调用模型"


def test_summary_and_keywords_ignore_direction(
    client, make_user, bearer, make_document, monkeypatch
):
    """总结与关键词不属于翻译方向范畴，传了 direction 也只是被忽略，不应报错。"""
    user = make_user(email="d6@imut.edu.cn")
    doc = make_document(owner=user, abstract="Additive manufacturing of alloys.")
    _stub_llm(monkeypatch, {"summary": "摘要", "keywords": ["增材制造"]})

    resp = client.post(
        "/api/v1/translate/summary",
        json={"document_id": str(doc.id), "direction": "zh2en"},
        headers=bearer(user),
    )
    assert resp.status_code == 200
    assert resp.json()["summary"] == "摘要"
