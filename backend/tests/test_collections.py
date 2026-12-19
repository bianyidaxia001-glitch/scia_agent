"""文献集合（M1-1，2026-12-19）的接口用例。

覆盖：
1. 集合树：建根 / 建子 / 嵌套返回 / 计数
2. 同名校验（同级重名 409、不同父可同名、空名 422）与父集合不存在 404
3. 改名 / 移动（成环 422、移到根 parent_id=null）
4. 删除：级联删子树与关联，**文献不删**
5. 加入 / 移出文献（幂等、不可见跳过）
6. 列表筛选 `GET /library/documents?collection_id=`
7. 越权：别人的集合一律 404（不泄露存在性）

全部走接口（同 `test_library_projects.py` 的口径）。
"""

import uuid

from app.models.user import UserRole

COLLECTIONS = "/api/v1/library/collections"
DOCS = "/api/v1/library/documents"


def _create(client, headers, name: str, parent_id: str | None = None) -> dict:
    body = {"name": name}
    if parent_id is not None:
        body["parent_id"] = parent_id
    resp = client.post(COLLECTIONS, headers=headers, json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _import(client, headers, title: str) -> dict:
    """手工录入一篇文献（走真实接口，带可见性 / 归属）。"""
    resp = client.post(
        f"{DOCS}/import",
        headers=headers,
        json={"source_type": "manual", "items": [{"title": title, "authors": ["张三"], "year": 2024}]},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _doc_id(imported: dict) -> str:
    """import 返回里取文献 id（`created[0]["id"]`）。"""
    return str(imported["created"][0]["id"])


# ---------------- 1. 集合树 ----------------


def test_collections_start_empty(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    body = client.get(COLLECTIONS, headers=headers).json()
    assert body == {"items": [], "total": 0}


def test_create_and_list_tree(client, make_user, bearer):
    """建一个根 + 一个子 → 列表是嵌套 children，total = 2。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    root = _create(client, headers, "票据市场一体化")
    child = _create(client, headers, "监管距离", parent_id=root["id"])

    body = client.get(COLLECTIONS, headers=headers).json()
    assert body["total"] == 2
    assert len(body["items"]) == 1
    node = body["items"][0]
    assert node["name"] == "票据市场一体化"
    assert node["children"][0]["id"] == child["id"]
    assert node["children"][0]["parent_id"] == root["id"]


def test_delete_parent_counts_documents(client, make_user, bearer):
    """document_count 只数集合内文献（加入后树上的数字跟着变）。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    root = _create(client, headers, "ESG")
    doc = _doc_id(_import(client, headers, "ESG 与融资成本"))

    resp = client.post(
        f"{COLLECTIONS}/{root['id']}/documents", headers=headers, json={"document_ids": [doc]}
    )
    assert resp.status_code == 200 and resp.json()["changed"] == 1

    body = client.get(COLLECTIONS, headers=headers).json()
    assert body["items"][0]["document_count"] == 1


# ---------------- 2. 校验 ----------------


def test_duplicate_name_same_parent_409(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    _create(client, headers, "重复名")
    resp = client.post(COLLECTIONS, headers=headers, json={"name": "重复名"})
    assert resp.status_code == 409
    assert resp.json()["code"] == "COLLECTION_NAME_TAKEN"


def test_same_name_under_different_parent_is_allowed(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    a = _create(client, headers, "A")
    b = _create(client, headers, "B")
    _create(client, headers, "同名", parent_id=a["id"])
    created = _create(client, headers, "同名", parent_id=b["id"])  # 不同父下同名允许
    assert created["name"] == "同名"


def test_create_rejects_blank_name(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    resp = client.post(COLLECTIONS, headers=headers, json={"name": "   "})
    assert resp.status_code == 422
    assert resp.json()["code"] == "COLLECTION_NAME_EMPTY"


def test_create_under_missing_parent_404(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    resp = client.post(
        COLLECTIONS, headers=headers, json={"name": "孤儿", "parent_id": str(uuid.uuid4())}
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "COLLECTION_NOT_FOUND"


# ---------------- 3. 改名 / 移动 ----------------


def test_rename_collection(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    root = _create(client, headers, "旧名")
    resp = client.patch(f"{COLLECTIONS}/{root['id']}", headers=headers, json={"name": "新名"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "新名"
    assert client.get(COLLECTIONS, headers=headers).json()["items"][0]["name"] == "新名"


def test_move_into_descendant_is_cycle_422(client, make_user, bearer):
    """把父集合移进自己的子集合 → 成环，422。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    parent = _create(client, headers, "父")
    child = _create(client, headers, "子", parent_id=parent["id"])

    resp = client.patch(
        f"{COLLECTIONS}/{parent['id']}", headers=headers, json={"parent_id": child["id"]}
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "COLLECTION_CYCLE"


def test_move_to_root_with_null_parent(client, make_user, bearer):
    """`parent_id: null` 是有效值 = 移到根（不能和「没传」混为一谈）。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    parent = _create(client, headers, "父")
    child = _create(client, headers, "子", parent_id=parent["id"])

    resp = client.patch(
        f"{COLLECTIONS}/{child['id']}", headers=headers, json={"parent_id": None}
    )
    assert resp.status_code == 200
    assert resp.json()["parent_id"] is None

    body = client.get(COLLECTIONS, headers=headers).json()
    assert body["total"] == 2
    assert len(body["items"]) == 2  # 两个都成了根


# ---------------- 4. 删除 ----------------


def test_delete_cascades_subtree_but_keeps_documents(client, make_user, bearer):
    """删集合 = 删子树 + 关联；**文献还在**（也不影响它属于的别的集合）。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    root = _create(client, headers, "根")
    child = _create(client, headers, "子", parent_id=root["id"])
    other = _create(client, headers, "别的")
    doc = _doc_id(_import(client, headers, "被收藏的文献"))

    for cid in (root["id"], child["id"], other["id"]):
        client.post(
            f"{COLLECTIONS}/{cid}/documents", headers=headers, json={"document_ids": [doc]}
        )

    resp = client.delete(f"{COLLECTIONS}/{root['id']}", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["collections"] == 2  # 根 + 子
    assert body["links"] == 2

    after = client.get(COLLECTIONS, headers=headers).json()
    assert after["total"] == 1
    assert after["items"][0]["id"] == other["id"]
    # 文献还在
    docs = client.get(DOCS, headers=headers).json()
    assert docs["total"] == 1
    assert docs["items"][0]["title"] == "被收藏的文献"


# ---------------- 5. 加入 / 移出 ----------------


def test_add_documents_is_idempotent(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    col = _create(client, headers, "集合")
    a = _doc_id(_import(client, headers, "A"))
    b = _doc_id(_import(client, headers, "B"))

    first = client.post(
        f"{COLLECTIONS}/{col['id']}/documents", headers=headers, json={"document_ids": [a, b]}
    ).json()
    assert first == {"changed": 2, "skipped": 0}

    again = client.post(
        f"{COLLECTIONS}/{col['id']}/documents", headers=headers, json={"document_ids": [a, b]}
    ).json()
    assert again == {"changed": 0, "skipped": 2}


def test_add_skips_invisible_documents(client, make_user, bearer):
    """别人的私有文献加不进自己的集合（计 skipped，不泄露、不报错）。"""
    owner = make_user(role=UserRole.member, email="col-owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="col-other@imut.edu.cn")
    owner_doc = _doc_id(_import(client, bearer(owner), "owner 的私有文献"))

    headers = bearer(other)
    col = _create(client, headers, "other 的集合")
    resp = client.post(
        f"{COLLECTIONS}/{col['id']}/documents",
        headers=headers,
        json={"document_ids": [owner_doc]},
    ).json()
    assert resp == {"changed": 0, "skipped": 1}
    assert client.get(COLLECTIONS, headers=headers).json()["items"][0]["document_count"] == 0


def test_remove_documents(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    col = _create(client, headers, "集合")
    doc = _doc_id(_import(client, headers, "要移出的"))
    client.post(
        f"{COLLECTIONS}/{col['id']}/documents", headers=headers, json={"document_ids": [doc]}
    )

    resp = client.request(
        "DELETE",
        f"{COLLECTIONS}/{col['id']}/documents",
        headers=headers,
        json={"document_ids": [doc]},
    )
    assert resp.status_code == 200
    assert resp.json() == {"changed": 1, "skipped": 0}
    # 再移一次幂等
    again = client.request(
        "DELETE",
        f"{COLLECTIONS}/{col['id']}/documents",
        headers=headers,
        json={"document_ids": [doc]},
    ).json()
    assert again == {"changed": 0, "skipped": 1}


# ---------------- 6. 列表筛选 ----------------


def test_filter_documents_by_collection(client, make_user, bearer):
    """`GET /library/documents?collection_id=` 只返回该集合（直接）的文献。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    col = _create(client, headers, "筛选集合")
    in_doc = _doc_id(_import(client, headers, "在集合里的"))
    _import(client, headers, "不在集合里的")
    client.post(
        f"{COLLECTIONS}/{col['id']}/documents", headers=headers, json={"document_ids": [in_doc]}
    )

    resp = client.get(DOCS, headers=headers, params={"collection_id": col["id"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "在集合里的"


def test_filter_rejects_bad_collection_id(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    resp = client.get(DOCS, headers=headers, params={"collection_id": "not-a-uuid"})
    assert resp.status_code == 422
    assert resp.json()["code"] == "INVALID_COLLECTION_ID"


# ---------------- 7. 越权 ----------------


def test_other_users_collection_is_404(client, make_user, bearer):
    """别人的集合一律 404（列表 / 改名 / 删除 / 加文献 / 筛选 全部）。"""
    owner = make_user(role=UserRole.member, email="col-a@imut.edu.cn")
    other = make_user(role=UserRole.member, email="col-b@imut.edu.cn")
    col = _create(client, bearer(owner), "A 的集合")
    doc = _doc_id(_import(client, bearer(other), "B 的文献"))
    headers = bearer(other)

    assert client.get(COLLECTIONS, headers=headers).json()["total"] == 0
    assert (
        client.patch(f"{COLLECTIONS}/{col['id']}", headers=headers, json={"name": "改名"}).status_code
        == 404
    )
    assert client.delete(f"{COLLECTIONS}/{col['id']}", headers=headers).status_code == 404
    assert (
        client.post(
            f"{COLLECTIONS}/{col['id']}/documents", headers=headers, json={"document_ids": [doc]}
        ).status_code
        == 404
    )
    assert client.get(DOCS, headers=headers, params={"collection_id": col["id"]}).status_code == 404
