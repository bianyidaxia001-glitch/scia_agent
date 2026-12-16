"""趋势雷达（P7，2026-12-16）的测试。

守六件事：

1. **方向逐年计数**：只算可见文献、按 `subject` 分组、年份用 `year`（不是 created_at）；
2. **窗口外单列**：`year is null` → `no_year`；早于窗口 → `older`；都不混进任何一年；
3. **6 个方向都列**：窗口内为 0 的方向也列（不是「今年还剩几个方向」）；`peak_year` 对的；
4. **热词**：按标题 n-gram / 英文词与双词计数，≥ min_term_docs 才入榜，子串同文档集去重；
5. **趋势**：early = 前一半年份、recent = 后一半；delta = recent - early；trend 三值；
6. **纯查询**：不写库；`years` 越界 422；未登录 401；别人的私有文献不计。
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.services import trends as trends_service

TRENDS = "/api/v1/library/trends"


class TestWindowYears:
    def test_window_is_ascending_and_ends_this_year(self):
        years = trends_service._window_years(5, now=datetime(2026, 12, 16, tzinfo=timezone.utc))
        assert years == [2022, 2023, 2024, 2025, 2026]

    def test_window_length_matches(self):
        assert len(trends_service._window_years(3)) == 3
        assert len(trends_service._window_years(10)) == 10


class TestDirections:
    def test_counts_by_subject_and_year(self, client, db, make_user, bearer, make_document):
        user = make_user()
        docs = [
            ("金融", 2025, "Financial innovation and corporate fraud"),
            ("金融", 2025, "Financial constraints and firm investment"),
            ("金融", 2026, "Corporate governance and financial fraud"),
            ("财政税收", 2024, "Fiscal rules and public investment"),
        ]
        for subject, year, title in docs:
            doc = make_document(owner=user, title=title, year=year)
            doc.subject = subject
            db.commit()

        body = client.get(TRENDS, params={"years": 5}, headers=bearer(user)).json()
        by_name = {item["subject"]: item for item in body["directions"]}
        assert by_name["金融"]["total"] == 3
        assert by_name["金融"]["by_year"] == {"2022": 0, "2023": 0, "2024": 0, "2025": 2, "2026": 1}
        assert by_name["财政税收"]["total"] == 1
        assert by_name["财政税收"]["by_year"]["2024"] == 1
        assert by_name["金融"]["peak_year"] == 2025 or by_name["金融"]["peak_year"] == 2026
        assert body["window_total"] == 4

    def test_zero_direction_in_window_is_still_listed(self, client, db, make_user, bearer, make_document):
        """`数字经济` 只有 2020 年的文献（窗口外）—— 方向表里仍要有它，total=0。"""
        user = make_user()
        old = make_document(owner=user, title="Digital economy and firm performance", year=2020)
        old.subject = "数字经济"
        db.commit()
        fresh = make_document(owner=user, title="Financial policy and corporate fraud", year=2025)
        fresh.subject = "金融"
        db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        names = [item["subject"] for item in body["directions"]]
        assert "数字经济" in names
        digital = next(item for item in body["directions"] if item["subject"] == "数字经济")
        assert digital["total"] == 0
        assert digital["peak_year"] is None
        assert body["older"] == 1

    def test_no_year_and_older_are_separate(self, client, db, make_user, bearer, make_document):
        user = make_user()
        for subject, year in (("金融", 2025), ("金融", 2010)):
            doc = make_document(owner=user, title="Financial fraud evidence", year=year)
            doc.subject = subject
            db.commit()
        undated = make_document(owner=user, title="Financial fraud without year", year=2025)
        undated.year = None
        undated.subject = "金融"
        db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        fin = next(item for item in body["directions"] if item["subject"] == "金融")
        assert fin["total"] == 1  # 只有 2025 那篇
        assert body["no_year"] == 1
        assert body["older"] == 1
        assert body["window_total"] == 1
        assert body["total_visible"] == 3

    def test_no_subject_counted_separately(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc = make_document(owner=user, title="Financial fraud evidence", year=2025)
        doc.subject = None
        db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        assert body["no_subject"] == 1
        assert body["directions"] == []
        assert body["window_total"] == 1

    def test_private_document_of_others_not_counted(self, client, db, make_user, bearer, make_document):
        owner = make_user(email="owner@imut.edu.cn")
        other = make_user(email="other@imut.edu.cn")
        doc = make_document(owner=owner, title="Financial fraud", year=2025, visibility="private")
        doc.subject = "金融"
        db.commit()

        body = client.get(TRENDS, headers=bearer(other)).json()
        assert body["total_visible"] == 0
        assert body["directions"] == []


class TestHotTerms:
    def test_term_needs_min_docs(self, client, db, make_user, bearer, make_document):
        user = make_user()
        titles = [
            "Corporate fraud evidence from listed firms",
            "Corporate fraud and governance",
            "Corporate fraud in emerging markets",
        ]
        for title in titles:
            doc = make_document(owner=user, title=title, year=2025)
            doc.subject = "金融"
            db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        terms = {item["term"]: item for item in body["hot_terms"]}
        # `corporate` / `fraud` 与双词 `corporate fraud` 文档集相同 → 只留更长的双词
        assert terms["corporate fraud"]["total"] == 3
        assert "emerging" not in terms  # 只出现 1 篇（<3）
        assert body["min_term_docs"] == 3

    def test_substring_with_same_docset_is_dropped(self, client, db, make_user, bearer, make_document):
        """`listed` 与 `listed firms` 文档集相同 → 只留 `listed firms`。"""
        user = make_user()
        for title in (
            "Corporate fraud in listed firms",
            "Governance in listed firms",
            "Fraud evidence from listed firms",
        ):
            doc = make_document(owner=user, title=title, year=2025)
            doc.subject = "金融"
            db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        terms = {item["term"] for item in body["hot_terms"]}
        assert "listed firms" in terms
        assert "listed" not in terms

    def test_chinese_ngram_kept_whole(self, client, db, make_user, bearer, make_document):
        user = make_user()
        for title in (
            "全国统一大市场建设与企业创新",
            "全国统一大市场与要素流动",
            "全国统一大市场建设研究",
        ):
            doc = make_document(owner=user, title=title, year=2024)
            doc.subject = "金融"
            db.commit()

        body = client.get(TRENDS, headers=bearer(user)).json()
        terms = {item["term"] for item in body["hot_terms"]}
        assert "全国统一大市场" in terms or "统一大市场" in terms
        assert "全国统" not in terms  # 子串同文档集 → 被去重
        assert "统一大市" not in terms

    def test_trend_up_down_flat(self, client, db, make_user, bearer, make_document):
        user = make_user()
        # 一个词前两年 0 篇、后两年 3 篇 → up
        for title in ("Fraud alpha", "Fraud beta", "Fraud gamma"):
            doc = make_document(owner=user, title=title, year=2026)
            doc.subject = "金融"
            db.commit()
        body = client.get(TRENDS, headers=bearer(user)).json()
        fraud = next(item for item in body["hot_terms"] if item["term"] == "fraud")
        assert fraud["early"] == 0 and fraud["recent"] == 3
        assert fraud["delta"] == 3
        assert fraud["trend"] == "up"

    def test_trend_down(self, client, db, make_user, bearer, make_document):
        user = make_user()
        for title in ("Policy alpha", "Policy beta", "Policy gamma"):
            doc = make_document(owner=user, title=title, year=2022)
            doc.subject = "金融"
            db.commit()
        body = client.get(TRENDS, headers=bearer(user)).json()
        policy = next(item for item in body["hot_terms"] if item["term"] == "policy")
        assert policy["trend"] == "down"
        assert policy["delta"] == -3

    def test_trend_flat(self, client, db, make_user, bearer, make_document):
        user = make_user()
        # 每篇的第二个词都不同 → 不会形成「同文档集的双词」把 transparency 挤掉
        for year, tag in ((2022, "alpha"), (2022, "beta"), (2026, "gamma"), (2026, "delta")):
            doc = make_document(owner=user, title=f"Transparency {tag} evidence", year=year)
            doc.subject = "金融"
            db.commit()
        body = client.get(TRENDS, headers=bearer(user)).json()
        t = next(item for item in body["hot_terms"] if item["term"] == "transparency")
        assert t["early"] == 2 and t["recent"] == 2
        assert t["delta"] == 0 and t["trend"] == "flat"


class TestParamsAndPurity:
    def test_years_bounds(self, client, make_user, bearer):
        user = make_user()
        assert client.get(TRENDS, params={"years": 2}, headers=bearer(user)).status_code == 422
        assert client.get(TRENDS, params={"years": 11}, headers=bearer(user)).status_code == 422
        assert client.get(TRENDS, params={"years": 3}, headers=bearer(user)).status_code == 200

    def test_top_terms_bounds(self, client, make_user, bearer):
        user = make_user()
        assert client.get(TRENDS, params={"top_terms": 0}, headers=bearer(user)).status_code == 422
        assert client.get(TRENDS, params={"top_terms": 51}, headers=bearer(user)).status_code == 422

    def test_requires_login(self, client):
        assert client.get(TRENDS).status_code == 401

    def test_response_shape_and_note(self, client, db, make_user, bearer, make_document):
        user = make_user()
        doc = make_document(owner=user, title="Corporate fraud", year=2025)
        doc.subject = "金融"
        db.commit()
        body = client.get(TRENDS, headers=bearer(user)).json()
        assert set(body) == {
            "years",
            "directions",
            "window_total",
            "total_visible",
            "no_year",
            "older",
            "no_subject",
            "hot_terms",
            "min_term_docs",
            "note",
        }
        assert len(body["years"]) == 5
        assert "不做预测" in body["note"]
        assert "不混入" in body["note"]

    def test_pure_query_does_not_mutate(self, client, db, make_user, bearer, make_document):
        from app.models.document import Document

        user = make_user()
        doc = make_document(owner=user, title="Corporate fraud evidence", year=2025)
        doc.subject = "金融"
        db.commit()
        before = db.query(Document).count()
        client.get(TRENDS, headers=bearer(user))
        client.get(TRENDS, params={"years": 3, "top_terms": 5}, headers=bearer(user))
        assert db.query(Document).count() == before
