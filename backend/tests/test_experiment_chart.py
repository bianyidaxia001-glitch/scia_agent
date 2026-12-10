"""实验出图（D1）：条件值解析 + 出图数据接口 + 图库的「数据已变」。

## 为什么三个层面都要测

1. **解析层**：`"200 W"` → `200`。这是全功能的地基，解析规则一错，
   下面两层全错，而且**图看起来仍然正常**（只是点全堆在原点或顺序诡异）。
2. **接口层**：可选轴、跳过的记录数、越权 404。少一条就是「界面上少个下拉选项」
   或「别人的实验被我拿去出图」，都不会报错。
3. **stale 判定层**：这是这个功能唯一要回答的问题（数据变了没有），
   判错的两种方向都糟 —— 误报让人学会忽略角标，漏报让人把旧图插进论文。
"""

from __future__ import annotations

import io
import json
import uuid

import pytest


def _png_bytes() -> bytes:
    pillow = pytest.importorskip("PIL.Image", reason="未安装 Pillow，跳过图库用例")
    buf = io.BytesIO()
    pillow.new("RGB", (20, 20), (200, 210, 220)).save(buf, format="PNG")
    return buf.getvalue()


def _create_record(
    client, bearer, user, *, title: str, conditions=None, metrics_key=None
) -> str:
    """建一条实验记录。

    `metrics_key` 是后端从 `metrics` 归一化出来的，所以要用 `metrics` 列表
    的形式传进去（`[{"name": ..., "value": ...}]`），不能直接写 key。
    """
    metrics = [
        {"name": name, "value": value, "unit": ""}
        for name, value in (metrics_key or {}).items()
    ]
    r = client.post(
        "/api/v1/experiment-records",
        json={
            "title": title,
            "status": "finished",
            "conditions": conditions or {},
            "metrics": metrics,
        },
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


class TestNumericParsing:
    """条件值 → 数的解析规则。"""

    def test_leading_number_with_unit(self):
        from app.services.experiment_chart import _to_number

        assert _to_number("200 W") == 200
        assert _to_number("800 mm/s") == 800
        assert _to_number("30 μm") == 30
        assert _to_number("0.8") == 0.8
        assert _to_number("1.2e-3") == pytest.approx(0.0012)

    def test_plain_numbers_pass_through(self):
        from app.services.experiment_chart import _to_number

        assert _to_number(200) == 200.0
        assert _to_number(99.2) == 99.2

    def test_negative_and_sign(self):
        from app.services.experiment_chart import _to_number

        assert _to_number("-0.081") == pytest.approx(-0.081)
        assert _to_number("+5") == 5.0

    def test_range_takes_start(self):
        """区间取起点是有损的 —— 但它是确定的行为，不是猜。"""
        from app.services.experiment_chart import _to_number

        assert _to_number("2009–2023") == 2009

    def test_non_numeric_returns_none_not_zero(self):
        """★ 解析不出来必须是 None。

        返回 0 的话，散点图会在原点堆一圈假点，而用户看不出那是失败。
        0 是合法测量值，不能拿它兼职表示「解析失败」。
        """
        from app.services.experiment_chart import _to_number

        assert _to_number("双层差分（DID）") is None
        assert _to_number("") is None
        assert _to_number(None) is None
        assert _to_number(True) is None  # bool 是 int 的子类，但不是测量值
        assert _to_number({"a": 1}) is None
        assert _to_number([1, 2]) is None

    def test_mid_string_number_is_not_parsed(self):
        """`"LPBF-200W"` 里的 200 是编号不是参数值，不能抠出来。"""
        from app.services.experiment_chart import _to_number

        assert _to_number("LPBF-200W") is None


class TestChartDataEndpoint:
    def test_lists_axes_and_builds_series(self, client, make_user, bearer):
        user = make_user()
        for power, density in [(200, 99.2), (250, 98.5), (300, 97.1)]:
            _create_record(
                client,
                bearer,
                user,
                title=f"{power}W 实验",
                conditions={"激光功率": f"{power} W"},
                metrics_key={"致密度": density},
            )

        first = _create_record(
            client,
            bearer,
            user,
            title="锚点记录",
            conditions={"激光功率": "200 W"},
            metrics_key={"致密度": 99.2},
        )

        r = client.get(
            f"/api/v1/experiment-records/{first}/chart-data"
            "?x_key=%E6%BF%80%E5%85%89%E5%8A%9F%E7%8E%87&y_key=%E8%87%B4%E5%AF%86%E5%BA%A6",
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert "激光功率" in body["x_keys"]
        assert "致密度" in body["y_keys"]
        # 4 条记录都有这两个键，所以 4 个点
        assert len(body["series"]) == 4
        assert all(isinstance(p["x"], (int, float)) for p in body["series"])
        assert all(p["record_id"] for p in body["series"])

    def test_records_missing_a_key_are_skipped_and_counted(
        self, client, make_user, bearer
    ):
        """缺键的记录被跳过，但 `skipped` 要报出来。"""
        user = make_user()
        anchor = _create_record(
            client, bearer, user, title="有全部键", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.0},
        )
        # 只填了指标，没有条件
        _create_record(
            client, bearer, user, title="缺条件", conditions={},
            metrics_key={"致密度": 98.0},
        )
        # 条件值不是数
        _create_record(
            client, bearer, user, title="条件非数", conditions={"功率": "双因素"},
            metrics_key={"致密度": 97.0},
        )

        r = client.get(
            f"/api/v1/experiment-records/{anchor}/chart-data?x_key=%E5%8A%9F%E7%8E%87&y_key=%E8%87%B4%E5%AF%86%E5%BA%A6",
            headers=bearer(user),
        )
        body = r.json()
        assert len(body["series"]) == 1
        assert body["skipped"] == 2
        assert body["total_records"] == 3

    def test_without_keys_returns_axis_candidates_only(
        self, client, make_user, bearer
    ):
        """不传 x/y 时只给可选轴 —— 前端首次打开面板就靠这个。"""
        user = make_user()
        record = _create_record(
            client, bearer, user, title="候选", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.0},
        )
        r = client.get(
            f"/api/v1/experiment-records/{record}/chart-data", headers=bearer(user)
        )
        assert r.status_code == 200
        body = r.json()
        assert body["series"] == []
        assert body["x_keys"]
        assert body["y_keys"]

    def test_cannot_read_others_record(self, client, make_user, bearer):
        owner = make_user(email="d1-owner@imut.edu.cn", username="d1owner")
        other = make_user(email="d1-other@imut.edu.cn", username="d1other")
        record = _create_record(client, bearer, owner, title="别人的")
        r = client.get(
            f"/api/v1/experiment-records/{record}/chart-data", headers=bearer(other)
        )
        assert r.status_code == 404


class TestFigureStale:
    def _upload(
        self, client, bearer, user, *, record_id: str, spec: dict
    ) -> dict:
        r = client.post(
            "/api/v1/figures",
            files={"file": ("f.png", _png_bytes(), "image/png")},
            data={
                "title": "散点图",
                "source": "experiment",
                "chart_kind": "scatter",
                "source_id": record_id,
                "chart_spec": json.dumps(spec, ensure_ascii=False),
            },
            headers=bearer(user),
        )
        assert r.status_code == 201, r.text
        return r.json()

    def test_spec_round_trip(self, client, make_user, bearer):
        user = make_user()
        record = _create_record(
            client, bearer, user, title="roundtrip", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.2},
        )
        spec = {
            "x_key": "功率",
            "y_key": "致密度",
            "kind": "scatter",
            "series": [{"record_id": record, "title": "roundtrip", "x": 200, "y": 99.2}],
        }
        created = self._upload(client, bearer, user, record_id=record, spec=spec)
        assert created["source"] == "experiment"
        assert created["source_id"] == record
        assert created["chart_spec"]["x_key"] == "功率"

    def test_not_stale_when_data_unchanged(self, client, make_user, bearer):
        user = make_user()
        record = _create_record(
            client, bearer, user, title="未变", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.2},
        )
        spec = {
            "x_key": "功率",
            "y_key": "致密度",
            "series": [{"record_id": record, "title": "未变", "x": 200, "y": 99.2}],
        }
        self._upload(client, bearer, user, record_id=record, spec=spec)

        r = client.get("/api/v1/figures", headers=bearer(user))
        item = r.json()["items"][0]
        assert item["is_stale"] is False

    def test_stale_after_metric_changed(self, client, make_user, bearer):
        """★ 改一条实验的指标 → 角标必须亮。"""
        user = make_user()
        record = _create_record(
            client, bearer, user, title="会变", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.2},
        )
        spec = {
            "x_key": "功率",
            "y_key": "致密度",
            "series": [{"record_id": record, "title": "会变", "x": 200, "y": 99.2}],
        }
        self._upload(client, bearer, user, record_id=record, spec=spec)

        # 改指标
        r = client.patch(
            f"/api/v1/experiment-records/{record}",
            json={"metrics": [{"name": "致密度", "value": 98.0, "unit": ""}]},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text

        r = client.get("/api/v1/figures", headers=bearer(user))
        item = r.json()["items"][0]
        assert item["is_stale"] is True, "数据变了但角标没亮"

    def test_adding_an_unrelated_record_does_not_go_stale(
        self, client, make_user, bearer
    ):
        """新加一条**缺某个键**的记录不算 stale —— 图上没有任何变化。

        这条是防误报的：误报会训练用户忽略角标，那时角标就等于不存在。
        """
        user = make_user()
        record = _create_record(
            client, bearer, user, title="原记录", conditions={"功率": "200 W"},
            metrics_key={"致密度": 99.2},
        )
        spec = {
            "x_key": "功率",
            "y_key": "致密度",
            "series": [{"record_id": record, "title": "原记录", "x": 200, "y": 99.2}],
        }
        self._upload(client, bearer, user, record_id=record, spec=spec)

        # 新加一条只有指标、没有条件的记录 → 它不会成为点
        _create_record(
            client, bearer, user, title="缺条件的新记录", conditions={},
            metrics_key={"致密度": 95.0},
        )

        r = client.get("/api/v1/figures", headers=bearer(user))
        assert r.json()["items"][0]["is_stale"] is False

    def test_legacy_figure_without_spec_is_not_stale(self, client, make_user, bearer):
        """旧图（没有 chart_spec）不能亮角标。"""
        user = make_user()
        r = client.post(
            "/api/v1/figures",
            files={"file": ("f.png", _png_bytes(), "image/png")},
            data={"title": "老图", "source": "upload"},
            headers=bearer(user),
        )
        assert r.status_code == 201
        r = client.get("/api/v1/figures", headers=bearer(user))
        assert r.json()["items"][0]["is_stale"] is False

    def test_experiment_source_requires_source_id(self, client, make_user, bearer):
        user = make_user()
        r = client.post(
            "/api/v1/figures",
            files={"file": ("f.png", _png_bytes(), "image/png")},
            data={"title": "缺来源", "source": "experiment"},
            headers=bearer(user),
        )
        assert r.status_code == 422
        assert r.json()["code"] == "EXPERIMENT_FIGURE_NEEDS_SOURCE"

    def test_invalid_chart_spec_rejected(self, client, make_user, bearer):
        user = make_user()
        r = client.post(
            "/api/v1/figures",
            files={"file": ("f.png", _png_bytes(), "image/png")},
            data={
                "title": "坏 spec",
                "source": "experiment",
                "source_id": str(uuid.uuid4()),
                "chart_spec": "{不是 json",
            },
            headers=bearer(user),
        )
        assert r.status_code == 422
        assert r.json()["code"] == "CHART_SPEC_INVALID"

    def test_non_experiment_source_drops_spec(self, client, make_user, bearer):
        """`source=upload` 即使传了 spec 也要丢掉 —— 否则会留下
        「上传图却挂着实验 id」这种谁也解释不了的组合。"""
        user = make_user()
        r = client.post(
            "/api/v1/figures",
            files={"file": ("f.png", _png_bytes(), "image/png")},
            data={
                "title": "上传图",
                "source": "upload",
                "source_id": str(uuid.uuid4()),
                "chart_spec": json.dumps({"x_key": "a", "y_key": "b"}),
            },
            headers=bearer(user),
        )
        assert r.status_code == 201
        assert r.json()["source_id"] is None
        assert r.json()["chart_spec"] is None
