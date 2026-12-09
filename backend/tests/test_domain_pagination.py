"""`/domain` 两个大表的分页（2026-12-09）。

## 这组用例守什么

改造前 `/domain` 的参数与缺陷表**各写死 `limit: 200`**，而库里实测有
**577 个参数 / 349 个缺陷** —— 377 + 149 条数据界面根本看不到。

用户当时的描述是「页面慢」，实测后端 8ms、前端渲染 200 行 292ms。
**但真正的 bug 不是慢，是不可达。**

所以这里要守三件事：
1. `offset` 真的生效（相邻两页无重叠、无遗漏）
2. `X-Total-Count` 与筛选条件**一致**（不是全表数）
3. 排序**稳定**（同 `created_at` 的行不会在翻页时重复或丢掉）

## 为什么第 3 条最重要

`ProcessParameter.created_at` 由同一批抽取写库，大量同值。
只按它排序时 SQLite 的返回顺序不保证稳定 → 翻页会出现「第 2 页又看到第 1 页的行」。
所以 `order_by` 补了 `id` 做二级键。没有这组用例，这个洞只在真实翻页时才露。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.domain import DefectAnnotation, ProcessParameter


def _desc_key(iso: str):
    """把 ISO 时间串转成「降序排序键」：取负的时间戳。

    直接用字符串比较会踩时区/格式差异（`+00:00` vs `Z`），所以解析成 datetime。
    """
    from datetime import datetime as _dt

    text = iso.replace("Z", "+00:00")
    try:
        ts = _dt.fromisoformat(text).timestamp()
    except ValueError:
        # 极少数格式差异时退回字符串比较，够用且不会误判成"排序正确"
        return text
    return -ts


def _ts(i: int) -> datetime:
    """同一批写库：前 8 条 created_at 完全相同，用来触发排序不稳定。"""
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return base if i < 8 else base + timedelta(minutes=i)


@pytest.fixture
def many_rows(db, make_user, make_document):
    """25 个参数 + 12 个缺陷，其中前 8 个参数的 created_at 完全相同。"""
    user = make_user(email="pager@imut.edu.cn")
    doc = make_document(owner=user)
    db.commit()

    for i in range(25):
        db.add(
            ProcessParameter(
                document_id=doc.id,
                canonical=f"参数{i:02d}",
                raw_term=f"参数{i:02d}",       # 必填
                value_min=float(i),
                value_max=float(i) + 1,
                unit="W",
                confidence=0.5 if i % 5 == 0 else 0.9,
                outlier=(i == 3),
                sentence="激光功率 250 W",     # 字段名是 sentence 不是 evidence
                char_start=i, char_end=i + 1,
                created_at=_ts(i),
            )
        )
    for i in range(12):
        db.add(
            DefectAnnotation(
                document_id=doc.id,
                canonical=f"缺陷{i:02d}",
                raw_term=f"缺陷{i:02d}",       # 必填
                category="孔隙",
                negated=(i % 2 != 0),
                evidence_kind="observed" if i % 2 == 0 else "suppressed",
                sentence="观察到未熔合缺陷",
                confidence=0.8,
                char_start=i, char_end=i + 1,
                created_at=_ts(i),
            )
        )
    db.commit()
    return doc, user


def test_parameters_offset_returns_disjoint_pages(client, bearer, many_rows) -> None:
    """相邻两页必须无重叠、无遗漏 —— 这是分页最基本的正确性。"""
    _, user = many_rows
    h = bearer(user)

    p1 = client.get("/api/v1/domain/parameters", params={"limit": 10, "offset": 0}, headers=h)
    p2 = client.get("/api/v1/domain/parameters", params={"limit": 10, "offset": 10}, headers=h)
    p3 = client.get("/api/v1/domain/parameters", params={"limit": 10, "offset": 20}, headers=h)
    assert p1.status_code == p2.status_code == p3.status_code == 200

    ids = [r["id"] for page in (p1, p2, p3) for r in page.json()]
    assert len(ids) == 25, f"三页合计应有 25 条，实得 {len(ids)}"
    assert len(set(ids)) == 25, "有重复行 —— 排序不稳定"


def test_ordering_contract_is_created_at_then_id(client, bearer, many_rows, db) -> None:
    """排序契约必须是 `(created_at DESC, id)`，**二级键不能省**。

    ## 为什么单测「三页不重复」抓不到这个

    第一版只断言「三页合计 25 条且 id 不重复」。把 `order_by` 里的 `id` 删掉，
    **这条测试照样全绿** —— 因为 SQLite 在小表上碰巧返回了稳定顺序。

    也就是说：那条用例证明不了「排序稳定」，它只是没触发不稳定。

    所以这里直接断言**返回顺序等于契约顺序**。合约是
    「created_at 降序，同值时按 id 升序」—— 去掉二级键后，8 条同时间戳的行
    会按 SQLite 的内部顺序返回（约等于插入顺序），与 id 升序不一致 → 立刻红。

    ## 为什么这条对用户有意义

    `created_at` 由同一批抽取写库，大量同值。没有二级键时翻页会
    「第 2 页又看到第 1 页的行」，而总数还是对的 —— 最难查的一类分页 bug。
    """
    _, user = many_rows
    h = bearer(user)

    rows = client.get(
        "/api/v1/domain/parameters", params={"limit": 100, "offset": 0}, headers=h
    ).json()
    assert len(rows) == 25

    created = {r["id"]: r["created_at"] for r in rows}
    actual = [r["id"] for r in rows]
    expected = sorted(actual, key=lambda i: (_desc_key(created[i]), i))
    assert actual == expected, (
        "返回顺序不符合 (created_at DESC, id) 契约 —— 检查 order_by 是否漏了 id 二级键"
    )


def test_parameters_total_count_in_header(client, bearer, many_rows) -> None:
    """`X-Total-Count` 要给总数，且**不随 limit 变化**。

    有了它前端才能算「共几页」，否则分页器只能显示上一页/下一页，
    用户不知道自己在第几页、还剩多少。
    """
    _, user = many_rows
    h = bearer(user)

    a = client.get("/api/v1/domain/parameters", params={"limit": 5}, headers=h)
    b = client.get("/api/v1/domain/parameters", params={"limit": 50}, headers=h)
    assert a.headers["X-Total-Count"] == "25"
    assert b.headers["X-Total-Count"] == "25"
    assert len(a.json()) == 5
    assert len(b.json()) == 25


def test_total_count_respects_filters(client, bearer, many_rows) -> None:
    """总数必须按**筛选后**的集合算，不是全表数。

    若总数用全表 `count(*)`，用户筛了「越界」看到 1 条，分页器却说「共 25 条」——
    翻到第 2 页是空的。这是分页最常见的错。
    """
    _, user = many_rows
    h = bearer(user)

    only_outliers = client.get(
        "/api/v1/domain/parameters", params={"outliers_only": True, "limit": 10}, headers=h
    )
    assert only_outliers.headers["X-Total-Count"] == "1"
    assert len(only_outliers.json()) == 1

    by_name = client.get(
        "/api/v1/domain/parameters", params={"canonical": "参数07"}, headers=h
    )
    assert by_name.headers["X-Total-Count"] == "1"

    # 置信度筛选：0.5 的有 5 条（i % 5 == 0）
    low = client.get(
        "/api/v1/domain/parameters", params={"min_confidence": 0.0, "limit": 50}, headers=h
    )
    assert low.headers["X-Total-Count"] == "25"
    high = client.get(
        "/api/v1/domain/parameters", params={"min_confidence": 0.6, "limit": 50}, headers=h
    )
    assert high.headers["X-Total-Count"] == "20"


def test_offset_beyond_end_returns_empty(client, bearer, many_rows) -> None:
    """offset 超出范围返回空数组而不是报错 —— 前端最后一页删数据后会遇到。"""
    _, user = many_rows
    r = client.get("/api/v1/domain/parameters", params={"offset": 999, "limit": 10}, headers=bearer(user))
    assert r.status_code == 200
    assert r.json() == []
    assert r.headers["X-Total-Count"] == "25"


def test_defects_pagination_and_count(client, bearer, many_rows) -> None:
    _, user = many_rows
    h = bearer(user)

    p1 = client.get("/api/v1/domain/defects", params={"limit": 5, "offset": 0}, headers=h)
    p2 = client.get("/api/v1/domain/defects", params={"limit": 5, "offset": 5}, headers=h)
    assert p1.headers["X-Total-Count"] == "12"
    ids = [r["id"] for r in p1.json() + p2.json()]
    assert len(ids) == 10
    assert len(set(ids)) == 10

    observed = client.get(
        "/api/v1/domain/defects", params={"evidence_kind": "observed", "limit": 50}, headers=h
    )
    assert observed.headers["X-Total-Count"] == "6"
    assert all(r["evidence_kind"] == "observed" for r in observed.json())


def test_negative_offset_rejected(client, bearer, many_rows) -> None:
    """负数 offset 必须 422，不能静默当成 0。

    静默纠正会让「前端算错页码」永远不被发现。
    """
    _, user = many_rows
    r = client.get("/api/v1/domain/parameters", params={"offset": -5}, headers=bearer(user))
    assert r.status_code == 422
