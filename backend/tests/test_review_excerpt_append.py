"""摘录追加进抽取表（A2，2026-12-09）。

## 这组用例守什么

这是全项目唯一一条「用户会直接撞上」的断链：精读页的摘录与综述页的抽取表
之间**原本没有任何代码通路**（`document_notes` 有表和 API，但全仓 grep 不到
任何把 note 与 review 关联的地方），用户只能人肉复制粘贴。

而问卷显示：边读边记笔记只有 16.7%，但「要点自动整理」有 58.3% ——
读了、也想整理，中间没有路。

所以这里守四件事：

1. **追加不是覆盖**：模型抽的三行结论不能被一句摘录顶掉（这是数据丢失）
2. **能投到哪里要算得准**：只列「这篇文献确实在表里」的综述
3. **重复点不会留重复句**：表是给别人看的
4. **越权挡在入口**：不能往别人的综述里写
"""

from __future__ import annotations

import uuid

import pytest

from app.models.review import Review
from app.models.user import UserRole
from app.services import review_edit

REVIEWS = "/api/v1/reviews"
FIRST_DOC = uuid.UUID("11111111-1111-1111-1111-111111111111")
SECOND_DOC = uuid.UUID("22222222-2222-2222-2222-222222222222")


def _cell(text: str = "激光功率 200–300 W", status: str = "ok") -> dict:
    return {
        "text": text,
        "keys": ["K1"] if text else [],
        "invalid_keys": [],
        "status": status,
    }


def _table(*, status: str = "ok", dimensions: list[str] | None = None) -> dict:
    dims = dimensions or ["方法", "样本"]
    return {
        "status": status,
        "reason": None if status == "ok" else "模型调用失败",
        "dimensions": dims,
        "rows": [
            {
                "document_id": str(FIRST_DOC),
                "document_title": "第一篇",
                "year": 2024,
                "venue": "AM",
                "cells": {d: _cell(f"{d}原文内容") for d in dims},
                "note": "",
            },
            {
                "document_id": str(SECOND_DOC),
                "document_title": "第二篇",
                "year": 2023,
                "venue": "JMP",
                "cells": {d: _cell("", "not_reported") for d in dims},
                "note": "",
            },
        ],
        "summary": {
            "documents": 2,
            "cells": len(dims) * 2,
            "ok": len(dims),
            "unsourced": 0,
            "not_reported": len(dims),
            "edited": 0,
            "cleared": 0,
        },
        "model": "stub",
        "prompt_version": "v1",
    }


def _make_review(
    db,
    user,
    *,
    table_status: str = "ok",
    status: str = "completed",
    doc_ids: list | None = None,
    dimensions: list[str] | None = None,
    title: str = "摘录追加测试",
) -> Review:
    review = Review(
        title=title,
        topic="激光熔覆",
        status=status,
        owner_id=user.id,
        # `doc_ids` 决定这篇文献"在不在综述里"，`list_targets` 会据它过滤
        doc_ids=doc_ids if doc_ids is not None else [str(FIRST_DOC), str(SECOND_DOC)],
        document_count=2,
        chunk_count=4,
        content={"sections": [], "extraction_table": _table(status=table_status, dimensions=dimensions)},
    )
    db.add(review)
    db.commit()
    db.refresh(review)
    return review


class TestAppend:
    def test_append_keeps_existing_text(self, client, db, make_user, bearer):
        """**追加不是覆盖** —— 模型抽的内容必须还在。

        这是本组最重要的一条。如果实现成"覆盖"，用户点一下「加入综述」
        就会把模型抽的三行结论换成他那一句话，而且界面看起来像"更新成功"。
        """
        user = make_user(email="a2-append@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(user),
            json={
                "review_id": str(review.id),
                "document_id": str(FIRST_DOC),
                "dimension": "方法",
                "excerpt": "他们用 200 W、800 mm/s",
            },
        )
        assert resp.status_code == 200, resp.text
        cell = resp.json()["cell"]
        assert "方法原文内容" in cell["text"], "原有内容被抹掉了"
        assert "他们用 200 W、800 mm/s" in cell["text"]
        assert cell["status"] == "edited"
        # 首次人工修改保留原值，供表里角标回看
        assert cell["original_text"] == "方法原文内容"

    def test_append_twice_is_idempotent(self, client, db, make_user, bearer):
        """同一段摘录点两次不会变成「A；A」。

        表是给别人看的，重复句会让人以为有两处证据。
        """
        user = make_user(email="a2-idem@imut.edu.cn")
        review = _make_review(db, user)
        body = {
            "review_id": str(review.id),
            "document_id": str(FIRST_DOC),
            "dimension": "方法",
            "excerpt": "重复的摘录",
        }

        first = client.post(f"{REVIEWS}/extraction/append", headers=bearer(user), json=body)
        assert first.status_code == 200, first.text
        second = client.post(f"{REVIEWS}/extraction/append", headers=bearer(user), json=body)
        assert second.status_code == 200, second.text

        text = second.json()["cell"]["text"]
        assert text.count("重复的摘录") == 1, f"重复了：{text}"
        # 第二次不该再记一笔
        assert second.json()["edits_total"] == first.json()["edits_total"]

    def test_append_into_empty_cell(self, client, db, make_user, bearer):
        """空格子追加后只有摘录本身，不带分隔符。"""
        user = make_user(email="a2-empty@imut.edu.cn")
        review = _make_review(db, user)

        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(user),
            json={
                "review_id": str(review.id),
                "document_id": str(SECOND_DOC),
                "dimension": "样本",
                "excerpt": "30 组试样",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["cell"]["text"] == "30 组试样"

    def test_append_too_long_rejected_with_readable_message(self, client, db, make_user, bearer):
        """超长时给出**可操作**的提示，而不是 500 或干巴巴的 422。

        ## 构造方式：先把格子撑到接近上限

        第一版直接追加 480 字，但现有内容只有 6 字 → 6 + 480 + 1 = 487，
        **没超过 500**，所以接口返回 200，用例红。不是实现的问题，是算术没算。

        这里先把现有内容改成 450 字（模拟"模型抽得很长"的真实情况），
        再追加 100 字 → 必然越界。
        """
        user = make_user(email="a2-long@imut.edu.cn")
        review = _make_review(db, user)
        # 把「方法」这格撑到 450 字（模拟模型抽得很满的一格）。
        #
        # ⚠ **必须整体替换 `content`，不能原地改嵌套 dict** ——
        # SQLAlchemy 的 JSON 列比的是对象身份，原地改它检测不到变化，
        # commit 会静默不写库。`review_edit.update_cell` 里那句
        # 「深拷贝：原地改会让 commit 静默不写库」说的就是这件事，
        # 我在测试里又踩了一次：改完 commit，接口读到的还是原来的 6 字。
        import copy as _copy

        content = _copy.deepcopy(review.content)
        content["extraction_table"]["rows"][0]["cells"]["方法"]["text"] = "原" * 450
        review.content = content
        db.commit()
        db.refresh(review)

        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(user),
            json={
                "review_id": str(review.id),
                "document_id": str(FIRST_DOC),
                "dimension": "方法",
                "excerpt": "新" * 100,
            },
        )
        assert resp.status_code == 422
        body = resp.json()
        assert body["code"] == "EXTRACTION_TEXT_TOO_LONG"
        assert "精简" in body["message"] or "换一个维度" in body["message"]

    def test_append_unknown_dimension_404(self, client, db, make_user, bearer):
        user = make_user(email="a2-dim@imut.edu.cn")
        review = _make_review(db, user)
        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(user),
            json={
                "review_id": str(review.id),
                "document_id": str(FIRST_DOC),
                "dimension": "不存在的列",
                "excerpt": "x",
            },
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "EXTRACTION_CELL_NOT_FOUND"

    def test_append_to_other_users_review_404(self, client, db, make_user, bearer):
        """不能往别人的综述里写。"""
        owner = make_user(email="a2-owner@imut.edu.cn")
        other = make_user(email="a2-other@imut.edu.cn")
        review = _make_review(db, owner)

        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(other),
            json={
                "review_id": str(review.id),
                "document_id": str(FIRST_DOC),
                "dimension": "方法",
                "excerpt": "偷偷写一句",
            },
        )
        assert resp.status_code == 404

    def test_append_to_unfinished_review_409(self, client, db, make_user, bearer):
        """综述还没生成完不能写 —— 那时表可能还没建。"""
        user = make_user(email="a2-pending@imut.edu.cn")
        review = _make_review(db, user, status="running")
        resp = client.post(
            f"{REVIEWS}/extraction/append",
            headers=bearer(user),
            json={
                "review_id": str(review.id),
                "document_id": str(FIRST_DOC),
                "dimension": "方法",
                "excerpt": "x",
            },
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "REVIEW_NOT_EDITABLE"


class TestTargets:
    def test_lists_only_reviews_containing_this_document(self, client, db, make_user, bearer):
        """只列「这篇文献确实在表里」的综述。

        不在表里的投进去要新建一行，而那一行其它格子全空 ——
        抽取表的价值是横向对比，一行只有一格有内容等于没有。
        """
        user = make_user(email="a2-targets@imut.edu.cn")
        inside = _make_review(db, user, title="包含这篇的")
        _make_review(
            db, user, title="不包含这篇的", doc_ids=[str(uuid.uuid4())]
        )

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(user),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        titles = [x["review_title"] for x in body]
        assert titles == ["包含这篇的"], titles
        assert body[0]["review_id"] == str(inside.id)

    def test_targets_carry_dimensions_and_current_lengths(self, client, db, make_user, bearer):
        """维度顺序与表一致，并带上每格当前字数（前端据此提示"快满了"）。"""
        user = make_user(email="a2-dims@imut.edu.cn")
        _make_review(db, user, dimensions=["方法", "样本", "结论"])

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(user),
            params={"document_id": str(FIRST_DOC)},
        )
        body = resp.json()[0]
        assert body["dimensions"] == ["方法", "样本", "结论"]
        # `_table` 给每个维度填了「{维度}原文内容」，5 个字
        assert body["dimension_chars"]["方法"] == len("方法原文内容")

    def test_targets_skip_unusable_table(self, client, db, make_user, bearer):
        """没有可用抽取表的综述不列 —— 老综述的表是 `unavailable`，没有格子可投。"""
        user = make_user(email="a2-unusable@imut.edu.cn")
        _make_review(db, user, table_status="unavailable", title="没有表的")

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(user),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.json() == []

    def test_targets_skip_unfinished_review(self, client, db, make_user, bearer):
        user = make_user(email="a2-unfinished@imut.edu.cn")
        _make_review(db, user, status="running", title="还在生成的")

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(user),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.json() == []

    def test_targets_exclude_other_users_review(self, client, db, make_user, bearer):
        owner = make_user(email="a2-t-owner@imut.edu.cn")
        other = make_user(email="a2-t-other@imut.edu.cn")
        _make_review(db, owner, title="别人的综述")

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(other),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.json() == []

    def test_targets_empty_when_document_not_in_any_review(self, client, db, make_user, bearer):
        user = make_user(email="a2-none@imut.edu.cn")
        _make_review(db, user)
        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(user),
            params={"document_id": str(uuid.uuid4())},
        )
        assert resp.json() == []


class TestServiceLevel:
    """服务层直接测，覆盖接口层测不到的分支。"""

    def test_separator_is_chinese_semicolon(self, db, make_user) -> None:
        """多段摘录用「；」拼，不用换行。

        抽取表的一格在界面上是连续文字（换行会被 cell 样式吃掉），
        用「；」才能看出是并列关系。
        """
        user = make_user(email="a2-sep@imut.edu.cn")
        review = _make_review(db, user)
        cell, _summary, _n = review_edit.append_excerpt(
            db, review=review, editor=user, document_id=FIRST_DOC,
            dimension="方法", excerpt="第二段",
        )
        assert review_edit.APPEND_SEPARATOR == "；"
        assert cell["text"] == "方法原文内容；第二段"

    def test_blank_excerpt_rejected(self, db, make_user) -> None:
        user = make_user(email="a2-blank@imut.edu.cn")
        review = _make_review(db, user)
        from app.core.errors import ApiError

        with pytest.raises(ApiError) as exc:
            review_edit.append_excerpt(
                db, review=review, editor=user, document_id=FIRST_DOC,
                dimension="方法", excerpt="   ",
            )
        # `code` 是属性，不在异常消息里 —— 第一版写成 `in str(exc.value)`
        # 断言的是中文消息，抓不到码。
        assert exc.value.code == "EXCERPT_EMPTY"


class TestAdminVisibility:
    """admin 的可投目标必须与「能不能打开这份综述」一致。

    ## 为什么单列一个类

    `_get_review` 的规则是 `is_owner or is_admin` —— admin 能打开、能改任何综述的格子。
    而 `list_targets` 第一版只判 owner，于是 admin 遇到：

        打开综述 → 可以
        PATCH 改格子 → 可以
        查「这段摘录能投到哪」 → 空列表

    与 2026-12-09 修的 B9-15「详情能开、来源链 404」是同一类错位：
    **两个入口对"可见"的定义不一样**。
    """

    def test_admin_sees_other_users_review_as_target(self, client, db, make_user, bearer):
        owner = make_user(email="a2-adm-owner@imut.edu.cn")
        admin = make_user(email="a2-adm-admin@imut.edu.cn", role=UserRole.admin)
        review = _make_review(db, owner, title="别人的综述")

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(admin),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.status_code == 200, resp.text
        assert [x["review_id"] for x in resp.json()] == [str(review.id)]

    def test_normal_user_still_does_not_see_others(self, client, db, make_user, bearer):
        """放 admin 不能顺手放开所有人。"""
        owner = make_user(email="a2-norm-owner@imut.edu.cn")
        other = make_user(email="a2-norm-other@imut.edu.cn")
        _make_review(db, owner, title="别人的综述")

        resp = client.get(
            f"{REVIEWS}/extraction/targets",
            headers=bearer(other),
            params={"document_id": str(FIRST_DOC)},
        )
        assert resp.json() == []
