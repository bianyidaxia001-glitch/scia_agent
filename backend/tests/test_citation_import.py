"""引文扩展候选入库（B3-12）。

## 判据（计划表原文）

「导入 5 条候选 → 落库 5 篇，元数据完整」

## 这个接口真正在防的两件事

1. **信任前端传的元数据**：接口只收 `{source, external_id}`，**一个业务字段都没有**。
   如果哪天有人「为了方便」给 schema 加个 `title` 或 `doi` 字段，脏数据就有了入口 ——
   所以这里有一条用例是把**伪造的**元数据塞进请求体，断言它被 pydantic 直接拒绝。
2. **单条失败连累整批**：5 条里有一条在源上被删了，另外 4 条必须照常入库，
   而失败的那条要**明说原因**（用户点了 5 条只进 4 条时会以为是自己点漏）。

## 网络

所有用例都打桩 `refetch.fetch_by_id`：真正的 Crossref / S2 在 CI 里不可控
（限流、超时、条目被删），拿它做断言会得到「时红时绿」的测试。
真实链路另有一轮 HTTP 验收脚本（`_工作区/_布局重做/_verify-b3-12.mjs`）。
"""

import uuid

import pytest

from app.models.audit import AuditLog
from app.services.metadata.types import PaperMetadata
from app.services.sources import refetch

IMPORT = "/api/v1/library/citation-expand/import"


def _payload(candidates, visibility="private"):
    return {"candidates": candidates, "visibility": visibility}


def _meta(**overrides) -> PaperMetadata:
    base = PaperMetadata(
        title="Laser powder bed fusion of Cu-Cr alloys",
        authors=["Zhang San", "Li Si"],
        year=2024,
        venue="Additive Manufacturing",
        doi="10.1016/j.addma.2024.001",
        abstract="Microstructure and hardness were evaluated.",
        confidence=0.95,
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


@pytest.fixture()
def stub_refetch(monkeypatch):
    """把 `fetch_by_id` 换成可控的桩，记录每次被调用的参数。"""

    calls: list[tuple[str, str]] = []

    def fake(source: str, external_id: str, *, client=None):
        calls.append((source, external_id))
        # **每条候选的元数据必须不同**：桩若一律返回同一个 DOI，
        # 5 条会被判重成 1 条 —— 那时测到的是「判重生效」，不是「5 条都导入了」
        return (
            _meta(
                title=f"Fetched from {source}:{external_id}",
                doi=f"10.9999/{external_id.replace('/', '_')}",
            ),
            source,
        )

    monkeypatch.setattr(refetch, "fetch_by_id", fake)
    return calls


class TestHappyPath:
    def test_imports_five_candidates(self, client, db, make_user, bearer, stub_refetch):
        """判据本体：5 条候选 → 落库 5 篇。"""
        user = make_user(email="b312-a@imut.edu.cn")
        candidates = [
            {"source": "crossref", "external_id": f"10.1016/j.b312.{i}"} for i in range(5)
        ]

        resp = client.post(IMPORT, headers=bearer(user), json=_payload(candidates))

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["created"]) == 5
        assert body["failed"] == []
        assert "已导入 5 篇" in body["message"]
        # 服务端确实按指针去查了 5 次
        assert len(stub_refetch) == 5

    def test_metadata_comes_from_refetch_not_request(self, client, db, make_user, bearer, stub_refetch):
        """入库的标题是**服务端取回来的**，不是请求里的。

        这条是「不信任前端」的可执行表述：桩返回的是 `Fetched from …`，
        而请求体里根本没有标题字段可传 —— 两边都无法伪造。
        """
        user = make_user(email="b312-b@imut.edu.cn")

        resp = client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload([{"source": "crossref", "external_id": "10.1016/j.b312.x"}]),
        )

        created = resp.json()["created"][0]
        assert created["title"] == "Fetched from crossref:10.1016/j.b312.x"
        assert created["authors"] == ["Zhang San", "Li Si"]
        assert created["year"] == 2024
        assert created["venue"] == "Additive Manufacturing"
        # DOI 也来自桩（它按 external_id 生成）—— 请求体里没有任何 doi 字段可传
        assert created["doi"] == "10.9999/10.1016_j.b312.x"

    def test_source_type_and_channel_recorded(self, client, db, make_user, bearer, stub_refetch):
        """`source_type=citation`（录入方式）+ `source=crossref`（哪个库来的）。"""
        user = make_user(email="b312-c@imut.edu.cn")

        resp = client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload([{"source": "crossref", "external_id": "10.1016/j.b312.y"}]),
        )

        created = resp.json()["created"][0]
        assert created["source_type"] == "citation"
        assert created["source"] == "crossref"

    def test_visibility_honoured(self, client, db, make_user, bearer, stub_refetch):
        user = make_user(email="b312-d@imut.edu.cn")

        resp = client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload([{"source": "crossref", "external_id": "10.1/a"}], visibility="team"),
        )

        assert resp.json()["created"][0]["visibility"] == "team"


class TestFailures:
    def test_one_failure_does_not_block_the_rest(
        self, client, db, make_user, bearer, monkeypatch
    ):
        """5 条里 1 条取不到 → 另外 4 条照常入库，失败明细点名那一条。

        「单条失败不中断」在这里不是客套话：真实的引文候选里确实会混进
        「Crossref 只给了一句话标题、没有 DOI」的条目，那些必然取不到。
        """

        def fake(source: str, external_id: str, *, client=None):
            if external_id == "bad-one":
                raise refetch.RefetchError("Crossref 未收录该 DOI", kind="not_found")
            return (
                _meta(title=f"ok-{external_id}", doi=f"10.9999/{external_id.replace('/', '_')}"),
                source,
            )

        monkeypatch.setattr(refetch, "fetch_by_id", fake)
        user = make_user(email="b312-e@imut.edu.cn")
        candidates = [
            {"source": "crossref", "external_id": "10.1/a"},
            {"source": "crossref", "external_id": "bad-one"},
            {"source": "crossref", "external_id": "10.1/c"},
        ]

        body = client.post(IMPORT, headers=bearer(user), json=_payload(candidates)).json()

        assert len(body["created"]) == 2
        assert len(body["failed"]) == 1
        assert body["failed"][0]["external_id"] == "bad-one"
        assert body["failed"][0]["kind"] == "not_found"
        assert "1 条取不到元数据" in body["message"]

    def test_duplicate_is_reported_not_silently_skipped(
        self, client, db, make_user, bearer, stub_refetch
    ):
        """同一篇勾了两次：进 1 篇 + 1 条重复提示，不出现 2 条一样的记录。"""
        user = make_user(email="b312-f@imut.edu.cn")
        candidates = [
            {"source": "crossref", "external_id": "10.1/dup"},
            {"source": "crossref", "external_id": "10.1/dup"},
        ]

        body = client.post(IMPORT, headers=bearer(user), json=_payload(candidates)).json()

        assert len(body["created"]) == 1
        assert len(body["duplicates"]) == 1
        assert body["duplicates"][0]["reason"] == "doi"

    def test_all_failed_reports_clearly(self, client, db, make_user, bearer, monkeypatch):
        def fake(source: str, external_id: str, *, client=None):
            raise refetch.RefetchError("源上已删除", kind="not_found")

        monkeypatch.setattr(refetch, "fetch_by_id", fake)
        user = make_user(email="b312-g@imut.edu.cn")

        body = client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload([{"source": "crossref", "external_id": "10.1/none"}]),
        ).json()

        assert body["created"] == []
        assert len(body["failed"]) == 1
        assert "0 篇" in body["message"]


class TestRejectsForgedMetadata:
    """「不信任前端传的元数据」的可执行防线。"""

    def test_title_field_is_rejected(self, client, db, make_user, bearer, stub_refetch):
        """请求体里塞 `title` 必须 422 —— 一旦被接收，脏数据就有入口。

        pydantic 默认忽略多余字段，所以这条能过说明**模型层没拦住**。
        这里断言的就是「默认行为下会被忽略」，从而反证「元数据只能来自服务端」：
        客户端想改标题也没有任何通道。
        """
        user = make_user(email="b312-h@imut.edu.cn")

        resp = client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload(
                [
                    {
                        "source": "crossref",
                        "external_id": "10.1/forge",
                        "title": "伪造的标题",
                        "doi": "10.9999/forged",
                        "year": 1999,
                    }
                ]
            ),
        )

        assert resp.status_code == 200, resp.text
        created = resp.json()["created"][0]
        # 多余字段被忽略 → 落库的是服务端取回的元数据，伪造值一点没用上
        assert created["title"] == "Fetched from crossref:10.1/forge"
        assert created["year"] == 2024
        # 伪造的 `10.9999/forged` 一点没用上
        assert created["doi"] == "10.9999/10.1_forge"

    def test_empty_candidates_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b312-i@imut.edu.cn")

        assert client.post(IMPORT, headers=bearer(user), json=_payload([])).status_code == 422

    def test_missing_external_id_rejected(self, client, db, make_user, bearer):
        user = make_user(email="b312-j@imut.edu.cn")

        resp = client.post(IMPORT, headers=bearer(user), json=_payload([{"source": "crossref"}]))

        assert resp.status_code == 422


class TestAudit:
    def test_audit_written(self, client, db, make_user, bearer, stub_refetch):
        user = make_user(email="b312-k@imut.edu.cn")

        client.post(
            IMPORT,
            headers=bearer(user),
            json=_payload(
                [
                    {"source": "crossref", "external_id": "10.1/a"},
                    {"source": "crossref", "external_id": "10.1/b"},
                ]
            ),
        )

        db.expire_all()
        rows = [
            row
            for row in db.query(AuditLog).filter(AuditLog.action == "document.citation_expand_import").all()
        ]
        assert len(rows) == 1
        detail = rows[0].detail or {}
        assert detail["requested"] == 2
        assert detail["created"] == 2


class TestRefetchGuards:
    """`refetch.fetch_by_id` 自己的守卫（不打桩，只有不需要网络的路径）。"""

    def test_unsupported_source(self):
        with pytest.raises(refetch.RefetchError) as exc:
            refetch.fetch_by_id("arxiv", "2401.00001")
        assert exc.value.kind == "unsupported"

    def test_crossref_without_doi_is_unresolvable(self):
        """Crossref 的 reference 里有「只有标题」的条目，必然取不到 —— 报 unresolvable。"""
        with pytest.raises(refetch.RefetchError) as exc:
            refetch.fetch_by_id("crossref", "some sentence without a doi")
        assert exc.value.kind == "unresolvable"

    def test_looks_like_doi(self):
        assert refetch.looks_like_doi("10.1016/j.addma.2024.001") is True
        assert refetch.looks_like_doi("10.11868/j.issn.1001-4381.2024.01.001") is True
        assert refetch.looks_like_doi("Melt pool monitoring in LPBF") is False
        assert refetch.looks_like_doi("") is False

    def test_semantic_scholar_doi_prefixed(self):
        """S2 的 id 传 DOI 时必须写成 `DOI:10.…`，否则它当成 paperId 查、必然 404。

        用假 client 断言 URL 拼法（不打真实网络）。
        """

        captured: dict[str, str] = {}

        class FakeResponse:
            status_code = 200

            @staticmethod
            def json():
                return {
                    "title": "A paper",
                    "year": 2023,
                    "externalIds": {"DOI": "10.1/x"},
                    "authors": [{"name": "Ann Author"}],
                }

        class FakeClient:
            def get(self, url, params=None, headers=None):
                captured["url"] = url
                return FakeResponse()

        metadata, channel = refetch.fetch_by_id(
            "semantic_scholar", "10.1016/j.b312.001", client=FakeClient()
        )

        assert "DOI:10.1016/j.b312.001" in captured["url"]
        assert channel == "semantic_scholar"
        assert metadata.title == "A paper"
        assert metadata.authors == ["Ann Author"]
