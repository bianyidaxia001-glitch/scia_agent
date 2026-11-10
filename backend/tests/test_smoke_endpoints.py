"""新增端点的冒烟回归（把"路由能通"变成可断言的事实）。

## 为什么需要这个文件

D-1 与 C-3 的实现都出现过同一类问题：service 层单测全绿，但端点函数里
`graph.subgraph(...)` 写成了未导入的别名，一请求就 500。

单元测试只覆盖 service，测不到"端点函数体里的名字对不对"。这类错误只能在
"真的打一次接口"时暴露，因此这里专门做端点层冒烟。

判定：2xx 与 4xx 都算通（4xx 说明路由与方法匹配，只是参数/权限被拒）；
只有 5xx 算失败。
"""

from __future__ import annotations

import uuid

MISSING_ID = "00000000-0000-0000-0000-000000000001"

# (方法, 路径, 请求体)
CASES: list[tuple[str, str, dict | None]] = [
    ("GET", "/api/v1/search/auto-import/status", None),
    ("GET", "/api/v1/library/topics", None),
    ("GET", "/api/v1/domain/graph/subgraph?max_nodes=10", None),
    ("GET", f"/api/v1/domain/graph/subgraph?center_id={MISSING_ID}", None),
    ("GET", "/api/v1/rag/capabilities", None),
    ("POST", "/api/v1/library/citation-expand", {"document_ids": [MISSING_ID], "direction": "references"}),
    ("POST", "/api/v1/library/citations/export", {"document_ids": [MISSING_ID], "style": "apa"}),
    ("GET", f"/api/v1/library/documents/{MISSING_ID}/notes", None),
    ("POST", f"/api/v1/library/documents/{MISSING_ID}/notes", {"content": "冒烟"}),
    ("POST", "/api/v1/library/notes/from-message", {"message_id": MISSING_ID, "document_id": MISSING_ID}),
    ("DELETE", f"/api/v1/library/notes/{MISSING_ID}", None),
    ("GET", f"/api/v1/qa/citations/{MISSING_ID}/context?origin=library", None),
    ("GET", f"/api/v1/reviews/{MISSING_ID}/export?format=docx", None),
    ("GET", f"/api/v1/reviews/{MISSING_ID}/export?format=latex", None),
    ("POST", f"/api/v1/ideas/{MISSING_ID}/to-plan", {"target_property": "致密度"}),
    # C04 引用池
    ("POST", f"/api/v1/papers/{MISSING_ID}/citations", {"document_id": MISSING_ID}),
    ("POST", f"/api/v1/papers/{MISSING_ID}/citations/renumber", None),
    ("DELETE", f"/api/v1/papers/{MISSING_ID}/citations/{MISSING_ID}", None),
]


def _call(client, method: str, path: str, body, headers):
    if method == "GET":
        return client.get(path, headers=headers)
    if method == "DELETE":
        return client.delete(path, headers=headers)
    return client.post(path, json=body, headers=headers)


def test_new_endpoints_do_not_return_5xx(client, make_user, bearer):
    """所有新增端点都不得因未导入的别名、参数绑定错误而 500。"""
    user = make_user(email="smoke@example.com")
    headers = bearer(user)

    failed: list[str] = []
    for method, path, body in CASES:
        response = _call(client, method, path, body, headers)
        if response.status_code >= 500:
            failed.append(f"{method} {path} -> {response.status_code}")

    assert not failed, "以下端点返回 5xx：\n" + "\n".join(failed)


def test_subgraph_endpoint_shape(client, make_user, bearer, db):
    """子图端点返回结构必须与前端契约一致（空图谱也不例外）。"""
    from app.models.domain import GraphEntity

    user = make_user(email="smoke-graph@example.com")
    entity = GraphEntity(
        entity_type="material",
        canonical_name="冒烟实体",
        normalized_name="冒烟实体",
        display_name="冒烟实体",
        attributes={},
        mention_count=1,
        document_count=1,
    )
    db.add(entity)
    db.commit()

    response = client.get(
        "/api/v1/domain/graph/subgraph?max_nodes=10", headers=bearer(user)
    )
    assert response.status_code == 200
    payload = response.json()
    for key in ("nodes", "edges", "center_id", "truncated", "total_nodes", "total_edges", "limit"):
        assert key in payload, f"子图响应缺少字段 {key}"
    assert isinstance(payload["nodes"], list)


def test_note_endpoints_roundtrip(client, make_document, make_user, bearer):
    """笔记的 建 → 列 → 删 全链路可用，且删除返回 204。"""
    user = make_user(email="smoke-note@example.com")
    document = make_document(owner=user, title="冒烟笔记文献")
    headers = bearer(user)

    created = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "这是一条冒烟笔记"},
        headers=headers,
    )
    assert created.status_code == 201
    note_id = created.json()["id"]

    listed = client.get(f"/api/v1/library/documents/{document.id}/notes", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = client.delete(f"/api/v1/library/notes/{note_id}", headers=headers)
    assert deleted.status_code == 204

    after = client.get(f"/api/v1/library/documents/{document.id}/notes", headers=headers)
    assert after.json() == []


def test_citation_export_endpoint(client, make_document, make_user, bearer):
    """导出端点要真能回文件，而不是只回 200。"""
    user = make_user(email="smoke-export@example.com")
    document = make_document(owner=user, title="冒烟导出文献")

    response = client.post(
        "/api/v1/library/citations/export",
        json={"document_ids": [str(document.id)], "style": "bibtex"},
        headers=bearer(user),
    )
    assert response.status_code == 200
    assert response.text.startswith("@article{")
    assert "冒烟导出文献" in response.text


def test_unknown_uuid_returns_404_not_500(client, make_user, bearer):
    """随机 UUID 找不到资源时必须 404，不能因为构造流程出错变 500。"""
    user = make_user(email="smoke-404@example.com")
    random_id = str(uuid.uuid4())
    response = client.delete(f"/api/v1/library/notes/{random_id}", headers=bearer(user))
    assert response.status_code == 404
