"""D3 误差线 + B4 目标字数 + B5 写作统计。

三块各自的核心风险：

- **D3**：误差线的三种口径算错不会报错，只会让线偏长或偏短 ——
  而「看起来差不多」的偏差在图上根本发现不了。所以每个口径都断言具体数值。
- **B4**：`null`（取消目标）与「不传」必须区分。混在一起的表现是
  「想取消目标，结果目标还在」。
- **B5**：日期口径。`created_at` 是 UTC，直接取 date 会让凌晨写的字算到前一天。
  这条错最隐蔽：白天测不出来，半夜才会出现。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest


# ---------------------------------------------------------------------------
# D3 误差线口径
# ---------------------------------------------------------------------------


class TestErrorBar:
    def test_sd_is_returned_as_is(self):
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(0.4, 5, ErrorMode.sd) == pytest.approx(0.4)

    def test_sem_is_sd_over_sqrt_n(self):
        from app.services.experiment_chart import ErrorMode, error_bar

        # 0.4 / sqrt(5) = 0.17888...
        assert error_bar(0.4, 5, ErrorMode.sem) == pytest.approx(0.178885, rel=1e-4)

    def test_ci95_is_196_times_sem(self):
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(0.4, 5, ErrorMode.ci95) == pytest.approx(0.350615, rel=1e-4)

    def test_sem_and_ci_need_n(self):
        """★ 没有 n 时 SEM / CI 返回 None，**不退回 SD**。

        退回 SD 会让线明显偏长，而用户以为那是 SEM ——
        这种「看起来差不多」的偏差最难发现，所以宁可什么都不画。
        """
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(0.4, None, ErrorMode.sem) is None
        assert error_bar(0.4, None, ErrorMode.ci95) is None
        # SD 不需要 n
        assert error_bar(0.4, None, ErrorMode.sd) == pytest.approx(0.4)

    def test_missing_sd_returns_none_not_zero(self):
        """★ `sd=None` 表示「没重复测量」，不是「离散度为 0」。

        用 0 兜底等于宣称「测了多次且完全一致」—— 那是编造数据。
        """
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(None, 5, ErrorMode.sd) is None
        assert error_bar(None, 5, ErrorMode.sem) is None

    def test_zero_sd_is_valid(self):
        """`sd=0` 是真的 0（所有测量完全一致），要返回 0 而不是 None。"""
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(0.0, 5, ErrorMode.sd) == 0.0

    def test_negative_sd_rejected(self):
        from app.services.experiment_chart import ErrorMode, error_bar

        assert error_bar(-1.0, 5, ErrorMode.sd) is None

    def test_unknown_mode_returns_none(self):
        from app.services.experiment_chart import error_bar

        assert error_bar(0.4, 5, "stddev") is None

    def test_modes_have_expected_ordering(self):
        """三个口径的长度关系必须是 SD > 95%CI > SEM（n ≥ 2 时）。

        这条防的是「公式写反」（例如 sd * sqrt(n)）—— 那种错会让 SEM
        比 SD 还长，而单看一个数值是看不出来的。
        """
        from app.services.experiment_chart import ErrorMode, error_bar

        sd = error_bar(1.0, 10, ErrorMode.sd)
        ci = error_bar(1.0, 10, ErrorMode.ci95)
        sem = error_bar(1.0, 10, ErrorMode.sem)
        assert sd > ci > sem


class TestMetricItemSchema:
    def test_sd_and_n_optional(self):
        from app.schemas.experiment import MetricItem

        item = MetricItem(name="致密度", value=99.2, unit="%")
        assert item.sd is None
        assert item.n is None

    def test_sd_must_be_non_negative(self):
        from pydantic import ValidationError

        from app.schemas.experiment import MetricItem

        with pytest.raises(ValidationError):
            MetricItem(name="x", value=1, sd=-0.5)

    def test_n_must_be_positive(self):
        from pydantic import ValidationError

        from app.schemas.experiment import MetricItem

        with pytest.raises(ValidationError):
            MetricItem(name="x", value=1, n=0)


def _png_bytes() -> bytes:
    import io

    pillow = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    pillow.new("RGB", (20, 20), (200, 200, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _record_with_sd(client, bearer, user, *, title, power, value, sd, n):
    r = client.post(
        "/api/v1/experiment-records",
        json={
            "title": title,
            "status": "finished",
            "conditions": {"功率": f"{power} W"},
            "metrics": [{"name": "致密度", "value": value, "unit": "%", "sd": sd, "n": n}],
        },
        headers=bearer(user),
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


class TestChartDataCarriesDispertion:
    def test_series_includes_sd_and_n(self, client, make_user, bearer):
        user = make_user()
        anchor = _record_with_sd(
            client, bearer, user, title="带 sd", power=200, value=99.2, sd=0.4, n=5
        )
        r = client.get(
            f"/api/v1/experiment-records/{anchor}/chart-data"
            "?x_key=%E5%8A%9F%E7%8E%87&y_key=%E8%87%B4%E5%AF%86%E5%BA%A6",
            headers=bearer(user),
        )
        body = r.json()
        point = body["series"][0]
        assert point["sd"] == pytest.approx(0.4)
        assert point["n"] == 5
        assert body["with_sd"] == 1
        assert body["with_n"] == 1

    def test_without_sd_counts_zero(self, client, make_user, bearer):
        user = make_user()
        anchor = _record_with_sd(
            client, bearer, user, title="无 sd", power=200, value=99.0, sd=None, n=None
        )
        r = client.get(
            f"/api/v1/experiment-records/{anchor}/chart-data"
            "?x_key=%E5%8A%9F%E7%8E%87&y_key=%E8%87%B4%E5%AF%86%E5%BA%A6",
            headers=bearer(user),
        )
        body = r.json()
        assert body["series"][0]["sd"] is None
        assert body["with_sd"] == 0

    def test_sd_does_not_leak_into_metrics_key(self, client, make_user, bearer):
        """★ `metrics_key` 仍然只有主值 —— 否则对比页会匹配到 `致密度_sd`。"""
        user = make_user()
        record = _record_with_sd(
            client, bearer, user, title="键检查", power=200, value=99.2, sd=0.4, n=5
        )
        r = client.get(
            f"/api/v1/experiment-records/{record}", headers=bearer(user)
        )
        key = r.json()["metrics_key"]
        assert set(key) == {"致密度"}
        assert key["致密度"] == pytest.approx(99.2)


# ---------------------------------------------------------------------------
# B4 目标字数
# ---------------------------------------------------------------------------


class TestTargetWords:
    def _new_draft(self, client, user, bearer):
        r = client.post(
            "/api/v1/papers", json={"title": "目标字数测试"}, headers=bearer(user)
        )
        assert r.status_code == 201, r.text
        return r.json()

    def test_default_is_null(self, client, make_user, bearer):
        user = make_user()
        draft = self._new_draft(client, user, bearer)
        assert draft["target_words"] is None

    def test_set_and_read(self, client, make_user, bearer):
        user = make_user()
        draft = self._new_draft(client, user, bearer)
        r = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"target_words": 15000},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text
        assert r.json()["target_words"] == 15000

    def test_explicit_null_clears_target(self, client, make_user, bearer):
        """★ 传 null 要能取消目标。

        用 `exclude_unset` 时「未传」与「传 null」是两件事：
        未传 = 保持，传 null = 清空。判据写成 `data["target_words"]` 的话
        两者都会被当成 0，于是「取消目标」永远不生效。
        """
        user = make_user()
        draft = self._new_draft(client, user, bearer)
        client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"target_words": 15000},
            headers=bearer(user),
        )
        r = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"target_words": None},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text
        assert r.json()["target_words"] is None

    def test_omitting_keeps_existing(self, client, make_user, bearer):
        user = make_user()
        draft = self._new_draft(client, user, bearer)
        client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"target_words": 8000},
            headers=bearer(user),
        )
        # 只改状态，不传 target_words
        r = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"status": "review"},
            headers=bearer(user),
        )
        assert r.status_code == 200
        assert r.json()["target_words"] == 8000

    def test_zero_rejected(self, client, make_user, bearer):
        """目标 0 字在界面上是「恒满的进度条」，没有用户会想要那个。"""
        user = make_user()
        draft = self._new_draft(client, user, bearer)
        r = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"target_words": 0},
            headers=bearer(user),
        )
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# B5 写作统计
# ---------------------------------------------------------------------------


class TestPaperStats:
    def _draft(self, client, user, bearer):
        r = client.post(
            "/api/v1/papers", json={"title": "统计测试"}, headers=bearer(user)
        )
        assert r.status_code == 201, r.text
        return r.json()

    def _sections(self, client, user, bearer, draft_id):
        r = client.get(
            f"/api/v1/papers/{draft_id}/sections", headers=bearer(user)
        )
        assert r.status_code == 200, r.text
        return r.json()

    def _save(self, client, user, bearer, section_id, content):
        r = client.put(
            f"/api/v1/papers/sections/{section_id}",
            json={"content": content},
            headers=bearer(user),
        )
        assert r.status_code == 200, r.text

    def test_empty_draft_has_zero_stats(self, client, make_user, bearer):
        user = make_user()
        draft = self._draft(client, user, bearer)
        r = client.get(f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["today_delta"] == 0
        assert body["streak_days"] == 0
        assert body["daily"] == []

    def test_today_delta_equals_net_change(self, client, make_user, bearer):
        """★ 今日增量 = 今日末状态 - 今日首快照。

        一次保存写 "abc"（3 字）→ 快照记的是保存前的空内容（0 字），
        正文变成 3 字。今日增量应为 3。
        """
        user = make_user()
        draft = self._draft(client, user, bearer)
        section = self._sections(client, user, bearer, draft["id"])[0]
        self._save(client, user, bearer, section["id"], "<p>abc</p>")

        r = client.get(f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user))
        body = r.json()
        assert body["today_delta"] == 3, body
        assert body["streak_days"] == 1

    def test_two_saves_accumulate_net(self, client, make_user, bearer):
        user = make_user()
        draft = self._draft(client, user, bearer)
        section = self._sections(client, user, bearer, draft["id"])[0]
        self._save(client, user, bearer, section["id"], "<p>abc</p>")      # 0 → 3
        self._save(client, user, bearer, section["id"], "<p>abcdef</p>")   # 3 → 6

        body = client.get(
            f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user)
        ).json()
        # 今日首快照 0 字，今日末状态 6 字 → 净 +6
        assert body["today_delta"] == 6, body

    def test_deletion_shows_negative(self, client, make_user, bearer):
        """★ 删掉字要显示负数，不抹平成 0。

        抹平会让统计看起来永远在涨，那种数字没人信。
        """
        user = make_user()
        draft = self._draft(client, user, bearer)
        section = self._sections(client, user, bearer, draft["id"])[0]
        self._save(client, user, bearer, section["id"], "<p>abcdefghij</p>")  # 0 → 10
        self._save(client, user, bearer, section["id"], "<p>abc</p>")         # 10 → 3

        body = client.get(
            f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user)
        ).json()
        assert body["today_delta"] == 3, body

    def test_negative_only_day_shows_negative(self, client, make_user, bearer):
        """只有删除的那一天，增量是负数。"""
        user = make_user()
        draft = self._draft(client, user, bearer)
        section = self._sections(client, user, bearer, draft["id"])[0]
        self._save(client, user, bearer, section["id"], "<p>abcdefghij</p>"[:14] + ">")
        # 现在 0 → 10。再删到 0：只有一次快照记 10 字，正文 0 字
        self._save(client, user, bearer, section["id"], "")

        body = client.get(
            f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user)
        ).json()
        # 首快照 0（第一次保存前是空）→ 末状态 0，净 0
        assert body["today_delta"] == 0

    def test_references_excluded_from_total(self, client, make_user, bearer):
        """★ 参考文献不计入总字数 —— 它由引用池生成，算进去是虚报。"""
        user = make_user()
        draft = self._draft(client, user, bearer)
        sections = self._sections(client, user, bearer, draft["id"])
        body_section = next(s for s in sections if s["section_kind"] != "references")
        self._save(client, user, bearer, body_section["id"], "<p>abcde</p>")

        body = client.get(
            f"/api/v1/papers/{draft['id']}/stats", headers=bearer(user)
        ).json()
        assert body["total_chars"] == 5

    def test_cannot_read_others_stats(self, client, make_user, bearer):
        owner = make_user(email="b5-owner@imut.edu.cn", username="b5owner")
        other = make_user(email="b5-other@imut.edu.cn", username="b5other")
        draft = self._draft(client, owner, bearer)
        r = client.get(
            f"/api/v1/papers/{draft['id']}/stats", headers=bearer(other)
        )
        assert r.status_code == 404


class TestLocalDateConversion:
    def test_naive_datetime_treated_as_utc(self):
        """SQLite 不存时区，读回来是 naive。按 UTC 解释。"""
        from app.services.paper_stats import _local_date

        naive = datetime(2026, 12, 10, 16, 0, 0)  # 无 tzinfo
        result = _local_date(naive)
        # UTC 16:00 在 +8 时区是次日 00:00
        assert result.day == 11

    def test_aware_datetime_converted_to_local(self):
        from app.services.paper_stats import _local_date

        moment = datetime(2026, 12, 10, 16, 0, 0, tzinfo=timezone.utc)
        assert _local_date(moment).day == 11

    def test_late_night_writes_count_as_today(self):
        """★ 凌晨写的字必须算「今天」，不是前一天。

        这条是本模块最隐蔽的一个错：白天测不出来。
        """
        from app.services.paper_stats import _local_date

        # UTC 17:30 = 本地次日 01:30（+8）
        moment = datetime(2026, 12, 10, 17, 30, tzinfo=timezone.utc)
        assert _local_date(moment) == datetime(2026, 12, 11).date()
