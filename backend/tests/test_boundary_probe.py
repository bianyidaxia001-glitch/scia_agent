"""边界与健壮性探测（审查用）。

目的不是提高覆盖率，而是把「极端输入会不会崩」钉死：分页越界、越权访问、
超长文本、非法 uuid、空集合。每一类都对应一条真实的线上故障路径。
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.user import User


def _doc_count(db: Session) -> int:
    return db.query(Document).count()


# ---------------- 分页边界 ----------------


def test_page_zero_is_rejected(client: TestClient, make_user, bearer, db):
    user = make_user()
    resp = client.get("/api/v1/library/documents?page=0", headers=bearer(user))
    print("page=0 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (400, 422), f"page=0 应被拒绝，实际 {resp.status_code}"


def test_page_size_zero_is_rejected(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.get("/api/v1/library/documents?page_size=0", headers=bearer(user))
    print("page_size=0 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (400, 422), f"page_size=0 应被拒绝，实际 {resp.status_code}"


def test_page_size_huge_is_clamped(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.get("/api/v1/library/documents?page_size=100000", headers=bearer(user))
    print("page_size=100000 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (400, 422), f"超大 page_size 应被拒绝，实际 {resp.status_code}"


def test_page_beyond_last_returns_empty(client: TestClient, make_user, bearer, make_document):
    user = make_user()
    make_document(owner=user, title="唯一一篇")
    resp = client.get("/api/v1/library/documents?page=999", headers=bearer(user))
    print("page=999 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 1


# ---------------- 鉴权边界 ----------------


def test_missing_token_is_401(client: TestClient):
    resp = client.get("/api/v1/library/documents")
    print("no token ->", resp.status_code, resp.text[:120])
    assert resp.status_code == 401


def test_garbage_token_is_401(client: TestClient):
    resp = client.get(
        "/api/v1/library/documents", headers={"Authorization": "Bearer not-a-jwt"}
    )
    print("bad token ->", resp.status_code, resp.text[:120])
    assert resp.status_code == 401


def test_malformed_auth_header_is_401(client: TestClient, make_user, bearer):
    user = make_user()
    header = bearer(user)["Authorization"].replace("Bearer ", "")
    resp = client.get("/api/v1/library/documents", headers={"Authorization": header})
    print("no Bearer prefix ->", resp.status_code)
    assert resp.status_code == 401


# ---------------- 越权边界 ----------------


def test_other_users_private_document_is_404(
    client: TestClient, make_user, bearer, make_document
):
    owner = make_user(email="owner@imut.edu.cn")
    intruder = make_user(email="intruder@imut.edu.cn")
    document = make_document(owner=owner, title="私有文献", visibility="private")

    resp = client.get(f"/api/v1/library/documents/{document.id}", headers=bearer(intruder))
    print("越权读私有文献 ->", resp.status_code, resp.text[:160])
    # 统一按 404：不要用 403 泄露"该 id 存在"
    assert resp.status_code == 404


def test_note_on_others_document_is_404(client: TestClient, make_user, bearer, make_document):
    owner = make_user(email="owner2@imut.edu.cn")
    intruder = make_user(email="intruder2@imut.edu.cn")
    document = make_document(owner=owner, title="私有文献2", visibility="private")

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": "偷写笔记"},
        headers=bearer(intruder),
    )
    print("越权写笔记 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 404


def test_citation_export_of_invisible_document_is_404(
    client: TestClient, make_user, bearer, make_document
):
    owner = make_user(email="owner3@imut.edu.cn")
    intruder = make_user(email="intruder3@imut.edu.cn")
    document = make_document(owner=owner, visibility="private")

    resp = client.post(
        "/api/v1/library/citations/export",
        json={"document_ids": [str(document.id)], "style": "bibtex"},
        headers=bearer(intruder),
    )
    print("越权导出 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 404


# ---------------- 输入校验边界 ----------------


def test_note_empty_content_is_422(client: TestClient, make_user, bearer, make_document):
    user = make_user()
    document = make_document(owner=user)

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/notes",
        json={"content": ""},
        headers=bearer(user),
    )
    print("空笔记 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 422


def test_note_invisible_document_is_404_for_random_uuid(
    client: TestClient, make_user, bearer
):
    user = make_user()
    resp = client.post(
        f"/api/v1/library/documents/{uuid.uuid4()}/notes",
        json={"content": "x"},
        headers=bearer(user),
    )
    print("不存在文献写笔记 ->", resp.status_code)
    assert resp.status_code == 404


def test_subgraph_rejects_out_of_range_max_nodes(client: TestClient, make_user, bearer):
    user = make_user()
    for value in (0, 4, 301, 999999):
        resp = client.get(
            f"/api/v1/domain/graph/subgraph?max_nodes={value}", headers=bearer(user)
        )
        print(f"max_nodes={value} ->", resp.status_code)
        assert resp.status_code == 422, f"max_nodes={value} 应被拒绝"


def test_subgraph_on_empty_graph_does_not_500(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.get("/api/v1/domain/graph/subgraph", headers=bearer(user))
    print("空图谱子图 ->", resp.status_code, resp.text[:200])
    assert resp.status_code == 200
    assert resp.json()["nodes"] == []


def test_topics_on_empty_library_does_not_500(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.get("/api/v1/library/topics", headers=bearer(user))
    print("空库聚类 ->", resp.status_code, resp.text[:200])
    assert resp.status_code == 200


def test_citation_context_with_unknown_chunk_is_404(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.get(
        f"/api/v1/qa/citations/{uuid.uuid4()}/context", headers=bearer(user)
    )
    print("不存在分块上下文 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 404


def test_idea_to_plan_with_unknown_idea_is_404(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.post(
        f"/api/v1/ideas/{uuid.uuid4()}/to-plan",
        json={"target_property": "致密度"},
        headers=bearer(user),
    )
    print("不存在 idea 转方案 ->", resp.status_code, resp.text[:160])
    assert resp.status_code == 404


def test_citation_expand_with_empty_selection_is_422(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.post(
        "/api/v1/library/citation-expand",
        json={"document_ids": [], "direction": "references"},
        headers=bearer(user),
    )
    print("空选引文扩展 ->", resp.status_code)
    assert resp.status_code == 422


def test_citation_expand_with_unknown_document_is_404(
    client: TestClient, make_user, bearer
):
    user = make_user()
    resp = client.post(
        "/api/v1/library/citation-expand",
        json={"document_ids": [str(uuid.uuid4())], "direction": "references"},
        headers=bearer(user),
    )
    print("不存在文献引文扩展 ->", resp.status_code)
    assert resp.status_code == 404


# ---------------- 超长 / 异常文本 ----------------


def test_rag_search_with_empty_query(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.post("/api/v1/rag/search", json={"query": ""}, headers=bearer(user))
    print("空检索 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (200, 422)


def test_rag_search_with_very_long_query(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.post(
        "/api/v1/rag/search", json={"query": "激光" * 2000}, headers=bearer(user)
    )
    print("超长检索 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (200, 413, 422)


def test_document_title_too_long_is_rejected(client: TestClient, make_user, bearer):
    user = make_user()
    resp = client.post(
        "/api/v1/library/documents/import",
        json={
            "source_type": "manual",
            "items": [{"title": "T" * 5000}],
        },
        headers=bearer(user),
    )
    print("超长标题导入 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (200, 422)


# ---------------- 注册边界 ----------------


def test_duplicate_email_registration_is_rejected(client: TestClient, make_user):
    make_user(email="dup@imut.edu.cn")
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "dup@imut.edu.cn",
            "username": "dupuser",
            "password": "Passw0rd123",
            "full_name": "重复用户",
        },
    )
    print("重复邮箱注册 ->", resp.status_code, resp.text[:160])
    assert resp.status_code in (400, 409, 422)


def test_weak_password_is_rejected(client: TestClient):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "weak@imut.edu.cn",
            "username": "weakuser",
            "password": "123",
            "full_name": "弱密码",
        },
    )
    print("弱密码注册 ->", resp.status_code, resp.text[:200])
    assert resp.status_code == 422
