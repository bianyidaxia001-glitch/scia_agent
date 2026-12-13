"""调用配额（M3-2）：检索 / 导入 / 生成三类，超限 429。

## 这套测试防的是什么

限流最容易出的两类缺陷，都不是"算错了"，而是**根本没生效**：

1. **分类失效**：规则表写的路径跟真实路由对不上 → 该限的没限，静默。
   2026-12-13 第一版把 14 条规则全写成不带 `/api/v1` 的短路径，
   全部匹配不到，整套配额静默失效。`test_path_rules_all_match_real_routes` 钉住这条。
2. **接了但没调**：`check()` 写好了，但没人在请求路径上调它。
   `test_search_is_limited_via_http` 走真实 HTTP，钉住"真的会 429"。

## 为什么测试要 `reset()`

计数是进程内的全局状态。不清的话，前一个用例用掉的额度会算到后一个头上 ——
表现为「单独跑绿、整体跑红」。

## 为什么要把限值调小，以及为什么用 `setenv` 而不是 `setattr`

配置默认 60 次/分钟。真按默认值测，一个用例要发 61 个请求才能触发 429，
慢且没必要。所以把它改成 2–3 次。

**必须用 `monkeypatch.setenv`**：`get_settings()` 每次调用都新建一个 `Settings()`
并重新读环境变量，改类属性（`monkeypatch.setattr(Settings, "X", 1)`）对
已构造的实例完全无效 —— 第一版就是这么写的，7 条用例全报
`AttributeError: 'ModelPrivateAttr' object has no attribute ...`。
"""

from __future__ import annotations

import pytest

from app.services import quota
from app.services.quota import KIND_GENERATE, KIND_IMPORT, KIND_SEARCH


@pytest.fixture(autouse=True)
def _clear_quota():
    """每个用例前后都清空计数。理由见模块 docstring。"""
    quota.reset()
    yield
    quota.reset()


@pytest.fixture
def set_quota(monkeypatch):
    """改配额限值。

    ## 为什么直接 patch `quota_for`，而不是改环境变量

    2026-12-13 试过两条路，都不稳：

    ① `monkeypatch.setattr(Settings, "QUOTA_...", 2)` —— pydantic 的字段是
       `ModelPrivateAttr`，改类属性对已构造实例完全无效，7 条用例全报
       `AttributeError`。
    ② `monkeypatch.setenv` + `get_settings.cache_clear()` —— 能生效，但
       **fixture 之间的 teardown 顺序会让环境变量泄漏到下一个用例**：
       后一条用例读到的是前一条设的值（表现为「设了 2 却按 1 报错」）。

    而这一组用例要验的是 `check()` 的**计数、豁免、分类独立**三件事，
    不是"pydantic 能不能读环境变量"（那是 pydantic 自己的事，也有别的用例覆盖）。
    所以直接给 `quota_for` 打桩：与被测逻辑解耦，也不会互相污染。

    真实配置项的默认值由 `config.py` 的注释说明，
    `test_real_config_defaults_are_sane` 单独守一道。
    """

    # 当前生效的限值。**跨多次 `_set` 调用累积** —— 否则
    # `set_quota(SEARCH=1)` 之后再 `set_quota(IMPORT=5)` 会把 SEARCH 重置回默认 60，
    # 表现为「明明设了 1 却不抛」（2026-12-13 踩过，`independent_per_kind` 那条红）。
    current: dict[str, int] = {
        "QUOTA_SEARCH_PER_MINUTE": 60,
        "QUOTA_IMPORT_PER_HOUR": 100,
        "QUOTA_GENERATE_PER_HOUR": 30,
    }

    def _set(**limits: int) -> None:
        """`_set(QUOTA_SEARCH_PER_MINUTE=2)`，与配置字段同名，读起来一致。"""
        from app.services.quota import Quota

        current.update(limits)
        table = {
            KIND_SEARCH: Quota(current["QUOTA_SEARCH_PER_MINUTE"], 60),
            KIND_IMPORT: Quota(current["QUOTA_IMPORT_PER_HOUR"], 3600),
            KIND_GENERATE: Quota(current["QUOTA_GENERATE_PER_HOUR"], 3600),
        }

        def _fake(kind: str):
            q = table.get(kind)
            # 与真实实现同一条口径：limit <= 0 表示不限
            return None if q is None or q.limit <= 0 else q

        monkeypatch.setattr(quota, "quota_for", _fake)

    return _set


def test_real_config_defaults_are_sane() -> None:
    """真实配置的默认值必须合理（不是 0，也不能大到形同虚设）。

    单独一条，因为其余用例都 patch 掉了 `quota_for` —— 没人守真实默认值的话，
    把 `QUOTA_GENERATE_PER_HOUR` 误写成 0 就等于关掉了生成配额，
    而所有测试仍然全绿。
    """
    from app.core.config import get_settings

    s = get_settings()
    assert 0 < s.QUOTA_SEARCH_PER_MINUTE <= 600, "检索配额应在 (0, 600] 内"
    assert 0 < s.QUOTA_IMPORT_PER_HOUR <= 10_000, "导入配额应在 (0, 10000] 内"
    assert 0 < s.QUOTA_GENERATE_PER_HOUR <= 1_000, (
        "生成配额应在 (0, 1000] 内 —— 写成 0 等于关掉，写成 10000 等于没有"
    )


def test_path_rules_all_match_real_routes() -> None:
    """规则表里的每条前缀都必须能匹配到真实路由。

    这是整套配额唯一的维护约定：**新增受控接口时要加规则**。
    加了但写错路径（少了 `/api/v1`、拼错单词）就会静默失效。

    ## 为什么这条测试自己调 `openapi()`

    校验逻辑在 `scripts/check_quota_rules.py`（独立脚本），不在 `create_app()` 里 ——
    因为 `openapi()` 要为 258 个路径生成 Schema，约 1.5 秒，放进 create_app 会
    让 3134 条用例每条的 client fixture 都多花 1.5 秒（实测全量从 5.5 分钟涨到 25 分钟）。

    但**测试里用一次是划算的**：一条测试 1.5 秒，换来「规则失效必红」。
    """
    from app.main import create_app

    from app.services import quota

    app = create_app()
    paths = set(app.openapi().get("paths") or {})
    assert paths, "openapi() 返回 0 条路径 —— 路由没注册成功"
    dead = quota._verify_paths_exist(paths)  # noqa: SLF001 - 就是要测这个函数
    assert not dead, f"这些规则匹配不到任何真实路径，等于没限：{dead}"


def test_classify_covers_three_kinds() -> None:
    """三个类别各自能被正确分类，GET 与健康检查不被限。"""
    assert quota.classify("/api/v1/rag/search", "POST") == KIND_SEARCH
    assert quota.classify("/api/v1/library/documents/import", "POST") == KIND_IMPORT
    assert quota.classify("/api/v1/library/documents/upload", "POST") == KIND_IMPORT
    # 补挂全文 / OCR / 合并：都走 `/library/documents/` 前缀
    assert quota.classify("/api/v1/library/documents/abc/fulltext", "POST") == KIND_IMPORT
    assert quota.classify("/api/v1/reviews", "POST") == KIND_GENERATE
    assert quota.classify("/api/v1/topics/plan", "POST") == KIND_GENERATE
    assert quota.classify("/api/v1/achievements/ppt/outline", "POST") == KIND_GENERATE

    # 读接口一律不限 —— 限住会让翻页莫名 429，收益接近零
    assert quota.classify("/api/v1/library/documents", "GET") is None
    assert quota.classify("/api/v1/reviews", "GET") is None
    # 健康检查不限
    assert quota.classify("/healthz", "POST") is None


def test_check_raises_after_limit(set_quota, db, make_user) -> None:
    """超过 limit 次就抛 429，`Retry-After` 有值。"""
    from app.core.errors import ApiError

    set_quota(QUOTA_SEARCH_PER_MINUTE=2)
    user = make_user(email="quota@imut.edu.cn")

    quota.check(user, KIND_SEARCH)
    quota.check(user, KIND_SEARCH)
    with pytest.raises(ApiError) as exc:
        quota.check(user, KIND_SEARCH)

    assert exc.value.status_code == 429
    assert exc.value.code == "QUOTA_EXCEEDED"
    assert exc.value.detail["kind"] == KIND_SEARCH
    assert exc.value.detail["retry_after_seconds"] >= 1


def test_super_admin_is_exempt(set_quota, db, make_user) -> None:
    """超管不限 —— 他要跑评测、批量导入、重建图谱。"""
    from app.models.user import UserRole

    set_quota(QUOTA_SEARCH_PER_MINUTE=1)
    root = make_user(email="root@x.com", role=UserRole.admin)

    for _ in range(10):
        quota.check(root, KIND_SEARCH)  # 不该抛


def test_org_admin_is_not_exempt(set_quota, db, make_user, make_org) -> None:
    """校管**不**豁免 —— 校管是客户侧的人，区别是权限不是额度。"""
    from app.core.errors import ApiError
    from app.models.user import UserRole

    set_quota(QUOTA_SEARCH_PER_MINUTE=2)
    org = make_org(name="A 大学", slug="a")
    boss = make_user(email="boss@a.edu.cn", role=UserRole.org_admin, org_id=org.id)

    quota.check(boss, KIND_SEARCH)
    quota.check(boss, KIND_SEARCH)
    with pytest.raises(ApiError):
        quota.check(boss, KIND_SEARCH)


def test_limit_zero_disables(set_quota, db, make_user) -> None:
    """`limit = 0` 表示该类不限（压测/排障用）。"""
    set_quota(QUOTA_SEARCH_PER_MINUTE=0)
    user = make_user(email="quota@imut.edu.cn")
    for _ in range(50):
        quota.check(user, KIND_SEARCH)


def test_quotas_are_independent_per_kind(set_quota, db, make_user) -> None:
    """检索用完了不影响导入 —— 三类各算各的。"""
    from app.core.errors import ApiError

    set_quota(QUOTA_SEARCH_PER_MINUTE=1)
    set_quota(QUOTA_IMPORT_PER_HOUR=5)
    user = make_user(email="quota@imut.edu.cn")

    quota.check(user, KIND_SEARCH)
    with pytest.raises(ApiError):
        quota.check(user, KIND_SEARCH)

    # 检索被限住了，导入还能用
    quota.check(user, KIND_IMPORT)  # 不该抛


def test_quotas_are_independent_per_user(set_quota, db, make_user) -> None:
    """A 用完不影响 B —— 按用户计数，不是全局。"""
    from app.core.errors import ApiError

    set_quota(QUOTA_SEARCH_PER_MINUTE=1)
    alice = make_user(email="alice@imut.edu.cn", username="alice")
    bob = make_user(email="bob@imut.edu.cn", username="bob")

    quota.check(alice, KIND_SEARCH)
    with pytest.raises(ApiError):
        quota.check(alice, KIND_SEARCH)

    quota.check(bob, KIND_SEARCH)  # bob 有自己的额度


def test_search_is_limited_via_http(
    set_quota, client, make_user, bearer, make_document
) -> None:
    """走真实 HTTP：检索超限返回 429 + `Retry-After`。

    **这条是真正钉住「接了」的**：前面几条只证明 `check()` 函数本身对，
    证明不了 `get_current_user` 里调了它。
    """
    set_quota(QUOTA_SEARCH_PER_MINUTE=2)
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    ok = 0
    limited = None
    for _ in range(5):
        resp = client.post(
            "/api/v1/rag/search", headers=bearer(user), json={"query": "test", "limit": 1}
        )
        if resp.status_code == 429:
            limited = resp
            break
        ok += 1

    assert limited is not None, (
        f"连发 5 次检索都没触发 429（成功 {ok} 次）—— "
        "配额没接在请求路径上，check() 写好了但没人调"
    )
    assert limited.json()["code"] == "QUOTA_EXCEEDED"
    assert "Retry-After" in limited.headers
    assert int(limited.headers["Retry-After"]) >= 1


def test_get_requests_are_not_limited(
    set_quota, client, make_user, bearer, make_document
) -> None:
    """GET 不该被限：翻页看文献是正常操作，限住体验极差且收益为零。"""
    set_quota(QUOTA_SEARCH_PER_MINUTE=1)
    user = make_user(email="member@imut.edu.cn")
    make_document(owner=user)

    for _ in range(10):
        resp = client.get("/api/v1/library/documents", headers=bearer(user))
        assert resp.status_code == 200
