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
