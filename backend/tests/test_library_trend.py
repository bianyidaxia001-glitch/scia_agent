"""文献入库趋势端点的用例（首页那 6 个点的数据源）。

改造前前端是分页拉全量文献在本地数月份：198 篇 2 次请求 / 226 KB。
改成聚合端点后，这条测试守着三件事：
口径按可见范围、月份**补齐**（空月返回 0）、只统计最近 N 个月。
"""

from datetime import datetime

from sqlalchemy import select

from app.models.document import Document

TREND = "/api/v1/library/documents/trend"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """把 (年, 月) 平移 delta 个月，返回新的 (年, 月)。"""
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _at(year: int, month: int, day: int = 1) -> datetime:
    return datetime(year, month, day, 12, 0, 0)


def test_empty_library_returns_six_zero_months(client, db, make_user, bearer) -> None:
    """空库也要返回 6 项、count 全 0 —— 前端不再补零。"""
    user = make_user()

    body = client.get(TREND, headers=bearer(user)).json()

    months = body["months"]
    assert len(months) == 6
    assert all(item["count"] == 0 for item in months)
    # 最后一项是本月
    now = datetime.now()
    assert months[-1]["month"] == f"{now.year:04d}-{now.month:02d}"


def test_months_are_consecutive_and_ascending(client, db, make_user, bearer) -> None:
    """月份连续且从早到晚，中间不跳月 —— 图表 X 轴直接用它。"""
    user = make_user()

    months = [item["month"] for item in client.get(TREND, headers=bearer(user)).json()["months"]]

    now = datetime.now()
    expected = []
    for offset in range(5, -1, -1):
        year, month = _shift_month(now.year, now.month, -offset)
        expected.append(f"{year:04d}-{month:02d}")
    assert months == expected


def test_counts_grouped_by_natural_month(
    client, db, make_user, bearer, make_document
) -> None:
    """按自然月分组：本月 2 篇、上月 1 篇，分别落在各自的桶里。"""
    user = make_user()
    now = datetime.now()
    last_year, last_month = _shift_month(now.year, now.month, -1)

    make_document(owner=user, title="本月一")
    make_document(owner=user, title="本月二")
    make_document(owner=user, title="上月一")

    rows = {row.title: row for row in db.scalars(select(Document)).all()}
    rows["本月一"].created_at = _at(now.year, now.month)
    rows["本月二"].created_at = _at(now.year, now.month)
    rows["上月一"].created_at = _at(last_year, last_month)
    db.commit()

    months = {item["month"]: item["count"] for item in client.get(TREND, headers=bearer(user)).json()["months"]}

    assert months[f"{now.year:04d}-{now.month:02d}"] == 2
    assert months[f"{last_year:04d}-{last_month:02d}"] == 1


def test_ignores_documents_older_than_window(
    client, db, make_user, bearer, make_document
) -> None:
    """12 个月前的文献不进入 6 个月窗口 —— 否则总数会莫名其妙变大。"""
    user = make_user()
    now = datetime.now()
    old_year, old_month = _shift_month(now.year, now.month, -12)

    make_document(owner=user, title="很久以前")
    doc = db.scalars(select(Document).where(Document.title == "很久以前")).one()
    doc.created_at = _at(old_year, old_month)
    db.commit()

    body = client.get(TREND, headers=bearer(user)).json()

    assert sum(item["count"] for item in body["months"]) == 0


def test_months_param_controls_window(client, db, make_user, bearer) -> None:
    """months=3 只返回 3 项；越界参数被 FastAPI 拦下。"""
    user = make_user()

    body = client.get(f"{TREND}?months=3", headers=bearer(user)).json()
    assert len(body["months"]) == 3

    assert client.get(f"{TREND}?months=0", headers=bearer(user)).status_code == 422
    assert client.get(f"{TREND}?months=25", headers=bearer(user)).status_code == 422


def test_trend_respects_visibility(client, db, make_user, bearer, make_document) -> None:
    """只数自己可见的：B 的私有文献不该出现在 A 的趋势里。

    趋势和列表走同一个 visible_condition；哪天有人给趋势单独写查询，这里会先炸。
    """
    a = make_user(email="trend-a@imut.edu.cn")
    b = make_user(email="trend-b@imut.edu.cn")
    make_document(owner=a, title="A 的")
    make_document(owner=b, title="B 的私有")

    now = datetime.now()
    rows = {row.title: row for row in db.scalars(select(Document)).all()}
    rows["A 的"].created_at = _at(now.year, now.month)
    rows["B 的私有"].created_at = _at(now.year, now.month)
    db.commit()

    months = {item["month"]: item["count"] for item in client.get(TREND, headers=bearer(a)).json()["months"]}

    assert months[f"{now.year:04d}-{now.month:02d}"] == 1


def test_trend_requires_auth(client) -> None:
    """未登录不能看趋势 —— 它按用户可见范围算。"""
    assert client.get(TREND).status_code == 401
