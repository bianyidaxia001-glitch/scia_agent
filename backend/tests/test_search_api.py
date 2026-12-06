"""检索配置与检索日志接口的验收用例（FR1.1 / FR1.2）。

检索源一律使用测试替身（monkeypatch），保证用例不依赖外部网络；
真实连通性由运行环境的「连接测试」验证（见验收矩阵 Sprint 4 验证记录）。
"""

import uuid

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.search import KeywordGroup, SearchHit, SearchRun
from app.models.user import UserRole
from app.services.sources.base import (
    SourceCapabilities,
    SourceError,
    SourceMeta,
    SourceRecord,
)

GROUPS = "/api/v1/search/keyword-groups"
SOURCES = "/api/v1/search/sources"
RUNS = "/api/v1/search/runs"
HITS_IMPORT = "/api/v1/search/hits/import"

GROUP_PAYLOAD = {
    "name": "激光增材制造缺陷",
    "description": "跟踪激光加工缺陷相关文献",
    "keywords": ["激光", "增材制造"],
    "synonyms": [["LPBF", "laser powder bed fusion"]],
    "boolean_logic": "AND",
    "sources": ["crossref", "arxiv"],
    "year_from": 2020,
    "year_to": 2024,
}

RECORDS = [
    SourceRecord(
        external_id="10.1016/j.addma.2024.001",
        title="激光增材制造中的孔隙缺陷研究",
        authors=["San Zhang"],
        year=2024,
        venue="Additive Manufacturing",
        doi="10.1016/j.addma.2024.001",
        abstract="研究了激光功率与孔隙缺陷的关系",
        url="https://doi.org/10.1016/j.addma.2024.001",
    ),
    SourceRecord(
        external_id="2401.01234",
        title="Melt pool monitoring in LPBF",
        authors=["Wei Chen"],
        year=2023,
        venue="arXiv",
        doi=None,
        abstract="激光增材制造熔池监测",
        url="https://arxiv.org/abs/2401.01234",
    ),
    SourceRecord(
        external_id="dup-of-001",
        title="同一篇文献的重复记录（标题不同，DOI 相同）",
        authors=[],
        year=2024,
        venue=None,
        doi="10.1016/J.Addma.2024.001",
        abstract=None,
        url=None,
    ),
]


class FakeAdapter:
    """检索源测试替身：按需返回固定记录或抛出指定错误。"""

    META = SourceMeta(
        name="crossref",
        label="Crossref（测试替身）",
        capabilities=SourceCapabilities(
            keywords=True, booleans=True, authors=True, venues=True, year_range=True
        ),
    )

    def __init__(self, records: list[SourceRecord] | None = None, error: SourceError | None = None):
        self.records = records or []
        self.error = error

    def format_query(self, query) -> str:  # noqa: ANN001
        return "TEST_QUERY:" + " AND ".join(" OR ".join(group) for group in query.term_groups)

    def search(self, query, *, client=None):  # noqa: ANN001, ANN202
        if self.error is not None:
            raise self.error
        return self.records


def _patch_adapters(monkeypatch, **by_source) -> None:
    """把 runner 与接口层用到的 get_adapter 替换为测试替身。

    仅替换开放源；需授权源（cnki / web_of_science 等）仍走真实注册表，
    以保证「需授权源必须被拒绝」的校验路径在用例中被真实覆盖。
    """
    from app.services.sources.registry import get_adapter as real_get_adapter

    def fake_get_adapter(name: str):
        if name in by_source:
            return by_source[name]
        if name in {"crossref", "arxiv", "pubmed", "semantic_scholar"}:
            return FakeAdapter(RECORDS)
        return real_get_adapter(name)

    monkeypatch.setattr("app.services.search.runner.get_adapter", fake_get_adapter)
    monkeypatch.setattr("app.api.v1.search.get_adapter", fake_get_adapter)


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


def _create_group(client, headers, **overrides) -> dict:
    payload = {**GROUP_PAYLOAD, **overrides}
    response = client.post(GROUPS, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------------------------
# 检索源清单与连接测试
# --------------------------------------------------------------------------------------


def test_list_sources_marks_unauthorized_sources(client, make_user, bearer) -> None:
    """源清单必须同时列出可用源与需授权源，避免用户误以为可以抓取。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.get(SOURCES, headers=bearer(user))

    assert resp.status_code == 200
    metas = {item["name"]: item for item in resp.json()}
    assert metas["crossref"]["enabled"] is True
    assert metas["pubmed"]["requires_auth"] is False
    assert metas["web_of_science"]["requires_auth"] is True
    assert metas["web_of_science"]["enabled"] is False
    assert "授权" in metas["cnki"]["notes"]
    assert metas["crossref"]["capabilities"]["year_range"] is True
    assert metas["semantic_scholar"]["capabilities"]["booleans"] is False


def test_source_connection_test_is_audited(client, db, make_user, bearer, monkeypatch) -> None:
    """连接测试应返回结论并写入审计（每源可独立验证 FR1.2）。"""
    user = make_user(email="member@imut.edu.cn")
    monkeypatch.setattr(
        "app.api.v1.search.connection_test",
        lambda name: (True, "连接正常，测试查询返回 2 条记录"),
    )

    resp = client.post(f"{SOURCES}/crossref/test", headers=bearer(user))

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["label"] == "Crossref"
    assert "连接正常" in body["message"]
    assert "search.source.test" in _actions(db)


def test_source_connection_test_reports_failure(client, make_user, bearer, monkeypatch) -> None:
    """连接失败应记为 failure 审计并返回原因。"""
    user = make_user(email="member@imut.edu.cn")
    monkeypatch.setattr(
        "app.api.v1.search.connection_test",
        lambda name: (False, "连接失败（network）：站点不可达"),
    )

    resp = client.post(f"{SOURCES}/arxiv/test", headers=bearer(user))

    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "network" in resp.json()["message"]


def test_unknown_source_connection_test_returns_404(client, make_user, bearer) -> None:
    """未知源返回 404。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(f"{SOURCES}/not-a-source/test", headers=bearer(user))

    assert resp.status_code == 404
    assert resp.json()["code"] == "SOURCE_UNAVAILABLE"


# --------------------------------------------------------------------------------------
# 关键词组（FR1.1）
# --------------------------------------------------------------------------------------


def test_create_keyword_group_returns_query_preview(client, db, make_user, bearer) -> None:
    """新建关键词组：返回规范化查询预览，并留痕。"""
    user = make_user(email="member@imut.edu.cn", full_name="张同学")

    body = _create_group(client, bearer(user))

    assert body["owner_display_name"] == "张同学"
    assert body["query_preview"] == "(激光) AND (增材制造) AND (LPBF OR laser powder bed fusion)"
    assert body["sources"] == ["crossref", "arxiv"]
    assert body["schedule"] == "manual"
    assert body["enabled"] is True
    assert "keyword_group.create" in _actions(db)


def test_create_keyword_group_rejects_unauthorized_source(client, make_user, bearer) -> None:
    """选择需授权源必须被拒绝，且提示需要授权。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        GROUPS, headers=bearer(user), json={**GROUP_PAYLOAD, "sources": ["web_of_science"]}
    )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert "需获得授权" in str(detail)


def test_create_keyword_group_rejects_duplicate_name(client, make_user, bearer) -> None:
    """同一创建者的重名关键词组应被拒绝。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    _create_group(client, headers)

    resp = client.post(GROUPS, headers=headers, json=GROUP_PAYLOAD)

    assert resp.status_code == 409
    assert resp.json()["code"] == "KEYWORD_GROUP_EXISTS"


def test_create_keyword_group_rejects_bad_year_range(client, make_user, bearer) -> None:
    """起始年份晚于结束年份应被拒绝。"""
    user = make_user(email="member@imut.edu.cn")

    resp = client.post(
        GROUPS, headers=bearer(user), json={**GROUP_PAYLOAD, "year_from": 2025, "year_to": 2020}
    )

    assert resp.status_code == 422


def test_only_admin_can_create_shared_group(client, make_user, bearer) -> None:
    """共享关键词组由管理员维护。"""
    member = make_user(email="member@imut.edu.cn")
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)

    denied = client.post(GROUPS, headers=bearer(member), json={**GROUP_PAYLOAD, "is_shared": True})
    assert denied.status_code == 403

    allowed = client.post(GROUPS, headers=bearer(admin), json={**GROUP_PAYLOAD, "is_shared": True})
    assert allowed.status_code == 201


def test_shared_group_is_visible_but_not_editable_by_members(
    client, db, make_user, bearer
) -> None:
    """共享组对所有会员可见，但仅管理员/创建者可修改（越权要留痕）。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    member = make_user(email="member@imut.edu.cn")
    shared = _create_group(client, bearer(admin), is_shared=True, name="公共：激光缺陷")

    listing = client.get(GROUPS, headers=bearer(member))
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["name"] == "公共：激光缺陷"

    resp = client.patch(
        f"{GROUPS}/{shared['id']}", headers=bearer(member), json={"description": "改一下"}
    )

    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"
    assert "permission.denied" in _actions(db)


def test_private_group_is_invisible_to_others(client, make_user, bearer) -> None:
    """他人私有组按不存在处理（不泄露存在性）。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    group = _create_group(client, bearer(owner))

    assert client.get(f"{GROUPS}/{group['id']}", headers=bearer(other)).status_code == 404
    assert client.get(GROUPS, headers=bearer(other)).json()["total"] == 0
    assert client.patch(
        f"{GROUPS}/{group['id']}", headers=bearer(other), json={"enabled": False}
    ).status_code == 404


def test_update_and_delete_group(client, db, make_user, bearer) -> None:
    """更新与删除关键词组（删除需级联清理检索历史）。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)

    updated = client.patch(
        f"{GROUPS}/{group['id']}",
        headers=headers,
        json={"keywords": ["激光"], "boolean_logic": "OR", "schedule": "weekly"},
    )
    assert updated.status_code == 200
    # 只改关键词与逻辑时，同义词组仍保留在查询表达式中
    assert updated.json()["query_preview"] == "(激光) OR (LPBF OR laser powder bed fusion)"
    assert updated.json()["schedule"] == "weekly"

    deleted = client.delete(f"{GROUPS}/{group['id']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"{GROUPS}/{group['id']}", headers=headers).status_code == 404
    assert "keyword_group.delete" in _actions(db)


def test_update_group_rejects_empty_sources(client, make_user, bearer) -> None:
    """不允许把检索源清空。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)

    resp = client.patch(f"{GROUPS}/{group['id']}", headers=headers, json={"sources": []})

    assert resp.status_code == 422
    assert resp.json()["code"] == "SOURCES_REQUIRED"


# --------------------------------------------------------------------------------------
# 执行检索与检索日志（FR1.2）
# --------------------------------------------------------------------------------------


def test_run_group_persists_runs_hits_and_completeness(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """执行检索：逐源记录日志、命中入库、给出字段完整率与审计。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)

    resp = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={})

    assert resp.status_code == 201
    body = resp.json()
    assert len(body["runs"]) == 2
    assert {run["source"] for run in body["runs"]} == {"crossref", "arxiv"}
    assert all(run["status"] == "success" for run in body["runs"])
    assert all(run["query_text"].startswith("TEST_QUERY:") for run in body["runs"])
    # 同源内按去重键去重（DOI 相同的一条被合并）
    assert all(run["result_count"] == 3 for run in body["runs"])
    assert all(run["applied_filters"]["year_range"] is True for run in body["runs"])
    assert body["aggregate_completeness"]["title"] == 1.0
    assert body["query_preview"] == "(激光) AND (增材制造) AND (LPBF OR laser powder bed fusion)"
    # B3-21：提示改成「几个源 / 几个失败 / 命中几条」。
    # 原来只写「全部成功」（指没有源报错），0 条与 200 条的文案一模一样。
    assert "失败源" not in body["message"]
    assert "命中 6 条" in body["message"]
    assert body["total_hits"] == 6
    assert body["zero_hits"] is False
    assert "search.run" in _actions(db)

    db.expire_all()
    stored_group = db.get(KeywordGroup, uuid.UUID(group["id"]))
    assert stored_group.last_run_at is not None
    hits = db.scalars(select(SearchHit)).all()
    assert len(hits) == 4  # 3 条去重后记录 × 2 个源

    ranked = client.get(f"{RUNS}/{body['runs'][0]['id']}/hits", headers=headers).json()
    scores = [item["relevance_score"] for item in ranked["items"]]
    assert scores == sorted(scores, reverse=True)


def test_run_group_records_per_source_failure(client, db, make_user, bearer, monkeypatch) -> None:
    """单个源失败不影响其它源，且失败原因被如实记录。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(
        monkeypatch,
        crossref=FakeAdapter(error=SourceError("Crossref 触发限流（HTTP 429）", kind="rate_limited")),
    )

    resp = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={})

    assert resp.status_code == 201
    runs = {run["source"]: run for run in resp.json()["runs"]}
    assert runs["crossref"]["status"] == "failed"
    assert "rate_limited" in runs["crossref"]["error"]
    assert runs["crossref"]["result_count"] == 0
    assert runs["arxiv"]["status"] == "success"
    assert "失败源：crossref" in resp.json()["message"]


def test_run_group_disabled_returns_409(client, make_user, bearer, monkeypatch) -> None:
    """已停用的关键词组不允许执行。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers, enabled=False)
    _patch_adapters(monkeypatch)

    resp = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={})

    assert resp.status_code == 409
    assert resp.json()["code"] == "KEYWORD_GROUP_DISABLED"


def test_run_group_rejects_unauthorized_source_override(client, make_user, bearer, monkeypatch) -> None:
    """临时覆盖目标源时也不能使用需授权源。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)

    resp = client.post(
        f"{GROUPS}/{group['id']}/run", headers=headers, json={"sources": ["cnki"]}
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "SOURCE_UNAVAILABLE"


def test_run_group_cannot_be_triggered_by_other_member(
    client, make_user, bearer, monkeypatch
) -> None:
    """不能触发他人私有关键词组的检索。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    group = _create_group(client, bearer(owner))
    _patch_adapters(monkeypatch)

    resp = client.post(f"{GROUPS}/{group['id']}/run", headers=bearer(other), json={})

    assert resp.status_code == 404


def test_runs_list_filters_and_visibility(client, db, make_user, bearer, monkeypatch) -> None:
    """检索日志支持来源/状态过滤，且只返回可见关键词组的记录。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    headers = bearer(owner)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)
    client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={})

    all_runs = client.get(RUNS, headers=headers).json()
    assert all_runs["total"] == 2
    assert {item["source"] for item in all_runs["items"]} == {"crossref", "arxiv"}
    assert all(item["group_name"] == "激光增材制造缺陷" for item in all_runs["items"])

    filtered = client.get(f"{RUNS}?source=arxiv&status=success", headers=headers).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["source"] == "arxiv"

    assert client.get(RUNS, headers=bearer(other)).json()["total"] == 0

    db.expire_all()
    assert len(db.scalars(select(SearchRun)).all()) == 2


def test_hits_filters_min_score_and_only_new(client, make_user, bearer, monkeypatch) -> None:
    """命中列表支持最低得分与「未入库」过滤。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)
    run_id = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={}).json()["runs"][0][
        "id"
    ]

    all_hits = client.get(f"{RUNS}/{run_id}/hits", headers=headers).json()
    # 3 条原始记录中两条 DOI 相同被合并 → 2 条命中
    assert all_hits["total"] == 2
    scores = [item["relevance_score"] for item in all_hits["items"]]
    # 词项组共 3 组（激光 / 增材制造 / LPBF 同义词组），故满分为 1.0 的 2/3 或 3/3
    assert all(0 < score <= 1 for score in scores)
    assert scores == sorted(scores, reverse=True)

    # 最低得分过滤：阈值高于实际得分时应无结果，阈值以下应保留
    assert client.get(f"{RUNS}/{run_id}/hits?min_score=0.9", headers=headers).json()["total"] == 0
    assert client.get(f"{RUNS}/{run_id}/hits?min_score=0.3", headers=headers).json()["total"] == 2

    top = client.get(f"{RUNS}/{run_id}/hits?min_score=0.3", headers=headers).json()["items"][0]
    assert "命中" in (top["score_reason"] or "")

    only_new = client.get(f"{RUNS}/{run_id}/hits?only_new=true", headers=headers).json()
    assert only_new["total"] == 2


def test_import_hits_creates_documents_then_skips_duplicates(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """把命中导入文献库：首次新建，二次导入同类文献应被跳过。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)
    run_id = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={}).json()["runs"][0][
        "id"
    ]
    hits = client.get(f"{RUNS}/{run_id}/hits", headers=headers).json()["items"]
    hit_ids = [item["id"] for item in hits]

    first = client.post(
        HITS_IMPORT,
        headers=headers,
        json={"hit_ids": hit_ids, "tags": ["检索导入"], "visibility": "team"},
    )

    assert first.status_code == 201
    body = first.json()
    assert len(body["created"]) == 2
    assert body["skipped"] == []
    assert body["created"][0]["tags"] == ["检索导入"]
    assert "search.import" in _actions(db)

    # 命中状态更新为已导入
    refreshed = client.get(f"{RUNS}/{run_id}/hits", headers=headers).json()["items"]
    assert {item["state"] for item in refreshed} == {"imported"}
    assert all(item["document_id"] for item in refreshed)

    # 「仅看未入库」必须排除已导入的命中（回归：曾只过滤 library_duplicate，导致已导入记录仍显示）
    assert client.get(f"{RUNS}/{run_id}/hits?only_new=true", headers=headers).json()["total"] == 0

    # 二次导入：文献库中已存在 → 跳过
    second = client.post(HITS_IMPORT, headers=headers, json={"hit_ids": hit_ids})
    assert second.status_code == 201
    assert second.json()["created"] == []
    assert len(second.json()["skipped"]) == 2
    assert "跳过 2 篇" in second.json()["message"]


def test_import_hits_builds_chunks_isolated_by_savepoint(
    client, db, make_user, bearer, monkeypatch
) -> None:
    """命中导入后必须建分块，且单篇分块失败不得影响其他篇、不得留下半截分块。

    回归两个曾经真实存在的缺陷（2026-11-07）：
    1. `import_hits` 只建 Document 不建 chunk → 文献进库却永远检索不到；
    2. 建块循环里只 `except: pass` 不回滚 → build_chunks 若 flush 了一部分 chunk
       后才抛错，这些半截行会被最后的 commit 一并提交，留下「只建了一半分块」的脏数据。
       修复方式是每篇用 savepoint（`begin_nested`）隔离：既回滚半截行，
       又不会像 `rollback()` 那样把已成功的其他篇一起撤销。
    """
    from app.models.chunk import DocumentChunk
    from app.services.search import runner as runner_module

    user = make_user(email="chunking@imut.edu.cn")
    headers = bearer(user)
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)
    run_id = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={}).json()["runs"][0][
        "id"
    ]
    hit_ids = [item["id"] for item in client.get(f"{RUNS}/{run_id}/hits", headers=headers).json()["items"]]

    real_build = runner_module.chunking.build_chunks
    calls = {"n": 0}

    def flaky_build(session, document, **kwargs):  # noqa: ANN001, ANN003
        """第一次正常建块；第二次先写入部分 chunk 再抛错，模拟中途失败。"""
        calls["n"] += 1
        if calls["n"] == 2:
            session.add(
                DocumentChunk(
                    document_id=document.id,
                    owner_id=document.owner_id,
                    chunk_index=0,
                    text="半截内容",
                    text_search="半截内容",
                    char_start=0,
                    char_end=4,
                    char_count=4,
                    source="abstract",
                )
            )
            session.flush()
            raise RuntimeError("模拟分块中途失败")
        return real_build(session, document, **kwargs)

    monkeypatch.setattr(runner_module.chunking, "build_chunks", flaky_build)

    response = client.post(HITS_IMPORT, headers=headers, json={"hit_ids": hit_ids})

    # 批量导入本身不应因单篇失败而整体 500
    assert response.status_code == 201
    assert len(response.json()["created"]) == 2

    chunk_rows = db.scalars(select(DocumentChunk)).all()
    # 失败的那篇不能留下半截分块
    assert all(row.text != "半截内容" for row in chunk_rows), "异常前 flush 的半截分块不应被提交"
    # 成功的那篇必须真建到块（否则又退回「进库但检索不到」的老问题）
    per_doc = {row.document_id for row in chunk_rows}
    assert len(per_doc) == 1, "只有未抛错的那篇应有分块"


def test_library_duplicate_hits_are_flagged(client, make_user, bearer, monkeypatch) -> None:
    """库中已有同 DOI 文献时，命中应被标记为重复且不计入新增。"""
    user = make_user(email="member@imut.edu.cn")
    headers = bearer(user)
    client.post(
        "/api/v1/library/documents/import",
        headers=headers,
        json={
            "source_type": "manual",
            "items": [{"title": "已有文献", "doi": "10.1016/j.addma.2024.001"}],
        },
    )
    group = _create_group(client, headers)
    _patch_adapters(monkeypatch)

    body = client.post(f"{GROUPS}/{group['id']}/run", headers=headers, json={}).json()

    assert all(run["new_count"] == 1 for run in body["runs"])
    run_id = body["runs"][0]["id"]
    hits = client.get(f"{RUNS}/{run_id}/hits", headers=headers).json()["items"]
    duplicated = [item for item in hits if item["library_duplicate"]]
    assert len(duplicated) == 1
    assert duplicated[0]["doi"] == "10.1016/j.addma.2024.001"


def test_import_hits_from_other_users_group_is_rejected(client, db, make_user, bearer, monkeypatch) -> None:
    """不能导入他人私有检索结果中的命中。"""
    owner = make_user(email="owner@imut.edu.cn")
    attacker = make_user(email="attacker@imut.edu.cn", username="attacker")
    group = _create_group(client, bearer(owner))
    _patch_adapters(monkeypatch)
    run_id = client.post(f"{GROUPS}/{group['id']}/run", headers=bearer(owner), json={}).json()[
        "runs"
    ][0]["id"]
    hit_ids = [
        item["id"]
        for item in client.get(f"{RUNS}/{run_id}/hits", headers=bearer(owner)).json()["items"]
    ]

    resp = client.post(HITS_IMPORT, headers=bearer(attacker), json={"hit_ids": hit_ids})

    assert resp.status_code == 404
    db.expire_all()
    assert db.scalars(select(SearchHit)).all()  # 命中未被删除或修改


def test_document_import_from_search_requires_auth(client) -> None:
    """未登录不得访问检索接口。"""
    assert client.get(SOURCES).status_code == 401
    assert client.get(GROUPS).status_code == 401
    assert client.get(RUNS).status_code == 401
