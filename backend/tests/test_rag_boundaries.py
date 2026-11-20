"""检索接口的边界与 `deep_rewrite` 开关行为。

覆盖两件事：
1. **入参边界**：空查询、超长查询、limit 越界走 422，不是 500；
2. **开关语义**：默认不调模型；开启深度改写但模型不可用时，必须退化成原查询返回 200，
   不能因为改写失败把整次检索打挂。
"""

from __future__ import annotations


def test_empty_query_is_rejected(client, make_user, bearer):
    user = make_user()
    resp = client.post("/api/v1/rag/search", headers=bearer(user), json={"query": ""})
    assert resp.status_code == 422


def test_too_long_query_is_rejected(client, make_user, bearer):
    user = make_user()
    resp = client.post("/api/v1/rag/search", headers=bearer(user), json={"query": "激" * 501})
    assert resp.status_code == 422


def test_limit_out_of_range_is_rejected(client, make_user, bearer):
    user = make_user()
    for value in (0, 51):
        resp = client.post(
            "/api/v1/rag/search", headers=bearer(user), json={"query": "porosity", "limit": value}
        )
        assert resp.status_code == 422, value


def test_default_search_does_not_call_llm(monkeypatch, client, make_user, make_document, bearer):
    """默认 deep_rewrite=false：词典未覆盖的中文查询**绝不触到模型**。

    用「一调用就炸」的假 chat_json 来守：只要代码偷偷走了模型路径，这个用例就会失败。
    这比断言返回体里的 mode 更硬 —— 后者只要字段改名就失效了。
    """
    user = make_user()
    make_document(owner=user)

    from app.services import llm as llm_module

    def _boom(*_args, **_kwargs):
        raise AssertionError("deep_rewrite=false 时不应调用大模型")

    monkeypatch.setattr(llm_module, "chat_json", _boom)

    resp = client.post(
        "/api/v1/rag/search",
        headers=bearer(user),
        json={"query": "某个词典里完全没覆盖的说法", "deep_rewrite": False},
    )

    assert resp.status_code == 200
    assert isinstance(resp.json()["total"], int)


def test_deep_rewrite_returns_200_when_model_missing(client, make_user, make_document, bearer):
    """开启深度改写但模型不可用 → 退化成原查询，仍返回 200。"""
    user = make_user()
    make_document(owner=user)

    resp = client.post(
        "/api/v1/rag/search",
        headers=bearer(user),
        json={"query": "某个词典里完全没覆盖的说法", "deep_rewrite": True},
    )

    assert resp.status_code == 200
