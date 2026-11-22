"""知识库检索的方向过滤（2026-11-22 文献库分区的 S1-2）。

两条用例守两件事：
1. 传 `project_id` 时，返回的片段**全部**来自该方向的文献；
2. 不传时行为与原来一致（全库）—— 这条防止「加了过滤把默认路径改坏」。

为什么用接口而不是服务层：过滤条件最终作用在 SQL 的 `base_conditions` 上，
但它要经过端点 → `search_with_expansion` → `rag.search_chunks` 三层透传，
任何一层漏传都会静默退化成「全库检索」（本项目踩过一次：`apiListDocuments`
的白名单式参数把 project_id 丢了）。接口测试能覆盖整条链路。
"""

from app.models.user import UserRole

PROJECTS = "/api/v1/library/projects"
IMPORT = "/api/v1/library/documents/import"
RAG = "/api/v1/rag/search"


def _import_with_text(client, headers, *, title: str, abstract: str) -> str:
    """导入一篇带摘要的文献（ensure_chunks 会把摘要切片，检索才有内容）。"""
    payload = {
        "source_type": "manual",
        "items": [{"title": title, "authors": ["作者"], "year": 2024, "abstract": abstract}],
    }
    resp = client.post(IMPORT, headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["created"][0]["id"]


def _create_project(client, headers, name: str, subject: str) -> str:
    resp = client.post(PROJECTS, headers=headers, json={"name": name, "subject": subject})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_rag_search_returns_only_chosen_project(
    client, make_user, bearer
) -> None:
    """按方向检索：命中片段必须全部来自该方向的文献。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)

    material = _create_project(client, headers, "材料方向", "material")
    finance = _create_project(client, headers, "金融方向", "finance")

    # 两篇都提同一个词（residual stress），但分属不同方向
    _import_with_text(
        client,
        headers,
        title="Residual stress in laser powder bed fusion",
        abstract="Residual stress and porosity are the main defects in additive manufacturing.",
    )
    _import_with_text(
        client,
        headers,
        title="Corporate governance and firm performance",
        abstract="Residual stress is not a finance concept but the word appears here.",
    )

    # 把两篇分别归到两个方向
    all_docs = client.get(
        "/api/v1/library/documents", headers=headers, params={"page_size": 100}
    ).json()["items"]
    mat_doc = next(d for d in all_docs if d["title"].startswith("Residual stress"))
    fin_doc = next(d for d in all_docs if d["title"].startswith("Corporate"))
    client.post(
        f"{PROJECTS.replace('/projects', '')}/documents/batch-project",
        headers=headers,
        json={"document_ids": [mat_doc["id"]], "project_id": material},
    )
    client.post(
        f"{PROJECTS.replace('/projects', '')}/documents/batch-project",
        headers=headers,
        json={"document_ids": [fin_doc["id"]], "project_id": finance},
    )

    scoped = client.post(
        RAG, headers=headers, json={"query": "residual stress", "project_id": material}
    ).json()
    assert scoped["items"], "材料方向应该有命中"
    titles = {item["document_title"] for item in scoped["items"]}
    assert titles == {"Residual stress in laser powder bed fusion"}, f"串方向了：{titles}"


def test_rag_search_without_project_still_searches_everything(
    client, make_user, bearer
) -> None:
    """不传方向时与改动前一致：两篇都能被召回（默认路径不能被过滤改坏）。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)

    _import_with_text(
        client,
        headers,
        title="Residual stress in laser powder bed fusion",
        abstract="Residual stress and porosity in additive manufacturing.",
    )
    _import_with_text(
        client,
        headers,
        title="Corporate governance and firm performance",
        abstract="Residual stress appears in this finance abstract as well.",
    )

    result = client.post(RAG, headers=headers, json={"query": "residual stress"}).json()
    titles = {item["document_title"] for item in result["items"]}
    assert len(titles) == 2, f"全库检索应召回两篇，实际：{titles}"
