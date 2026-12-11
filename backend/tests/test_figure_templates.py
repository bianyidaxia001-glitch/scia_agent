"""图样式模板（D2）测试。

## 守五件事

1. **换浏览器不丢** —— 这是整个功能存在的唯一理由。原来的实现在
   localStorage 里，换浏览器/清缓存就没了。所以「存了之后用**另一个客户端**
   （同一个用户）能读到」是必须真测的，而不是「同一个 client 能读到」。
2. **重名覆盖而不是报错** —— 用户的意图是「更新这一套」。
3. **上限 12 套，满了明确报 409** —— 不静默丢最新一条。
4. **别人读不到、改不了、删不了** —— 一律 404（不是 403，403 能被用来枚举）。
5. **范围校验在服务端** —— 绕过前端直接传 `title_size: 999` 必须 422。
   这条防的是「旧版前端存过 60，新版界面滑块停在 28 但图按 60 画」。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.figure_template import FigureTemplate

TEMPLATES = "/api/v1/figure-templates"

#: 一套合法样式。各字段都取范围中间值，改一个字段就能构造边界用例。
VALID_STYLE = {
    "title_size": 16,
    "axis_font_size": 12,
    "palette_index": 0,
    "legend_pos": "top",
    "show_label": False,
    "show_grid_x": False,
    "show_grid_y": True,
    "bar_width": 20,
    "line_width": 2,
    "smooth": False,
    "area": False,
    "ratio": "16:9",
}


def _style(**over) -> dict:
    return {**VALID_STYLE, **over}


class TestCreateAndList:
    def test_create_returns_row(self, client, make_user, bearer):
        user = make_user(email="d2-create@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "期刊 A", "style": _style()},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["name"] == "期刊 A"
        assert data["style"]["title_size"] == 16
        assert data["style"]["legend_pos"] == "top"

    def test_list_returns_newest_first(self, client, make_user, bearer):
        user = make_user(email="d2-order@imut.edu.cn")
        for name in ("第一套", "第二套", "第三套"):
            client.post(
                TEMPLATES,
                json={"name": name, "style": _style()},
                headers=bearer(user),
            )
        rows = client.get(TEMPLATES, headers=bearer(user)).json()
        assert [r["name"] for r in rows] == ["第三套", "第二套", "第一套"]

    def test_persisted_to_database(self, client, db, make_user, bearer):
        """**真的落在表里** —— 这是 D2 存在的唯一理由。

        ## 为什么不用「另一个 token 也能读到」来证明

        那样只能证明「数据不在 token 里」，证明不了「数据在服务端」——
        存 localStorage 的旧实现同样能过（同一个浏览器里读同一份 localStorage）。

        所以要直接查 `figure_templates` 表：行在，就说明换浏览器登录也在。
        """
        user = make_user(email="d2-cross@imut.edu.cn")
        client.post(
            TEMPLATES,
            json={"name": "期刊 B", "style": _style(title_size=20)},
            headers=bearer(user),
        )

        row = db.execute(
            select(FigureTemplate).where(FigureTemplate.owner_id == user.id)
        ).scalar_one()
        assert row.name == "期刊 B"
        # 落库的是 snake_case（后端命名），读出来由 `from_row` 转 camelCase
        assert row.style["title_size"] == 20
        assert row.style["legend_pos"] == "top"

        # 再从接口读一次，确认「表里的」与「接口给的」是同一份
        rows = client.get(TEMPLATES, headers=bearer(user)).json()
        assert len(rows) == 1
        assert rows[0]["style"]["title_size"] == 20

    def test_list_empty_for_new_user(self, client, make_user, bearer):
        user = make_user(email="d2-empty@imut.edu.cn")
        resp = client.get(TEMPLATES, headers=bearer(user))
        assert resp.status_code == 200
        assert resp.json() == []


class TestDuplicateName:
    def test_same_name_overwrites(self, client, make_user, bearer):
        """重名保存是**更新**，不是报错、也不是插两条。"""
        user = make_user(email="d2-dup@imut.edu.cn")
        first = client.post(
            TEMPLATES,
            json={"name": "期刊 A", "style": _style(title_size=14)},
            headers=bearer(user),
        ).json()
        second = client.post(
            TEMPLATES,
            json={"name": "期刊 A", "style": _style(title_size=22)},
            headers=bearer(user),
        )
        assert second.status_code == 201, second.text
        # 只有一条
        rows = client.get(TEMPLATES, headers=bearer(user)).json()
        assert len(rows) == 1
        assert rows[0]["style"]["title_size"] == 22
        # 覆盖不换 id（前端手里的 id 还能用）
        assert rows[0]["id"] == first["id"]

    def test_same_name_different_users_ok(self, client, make_user, bearer):
        """同门都投同一本刊，各存一套是正常的。"""
        alice = make_user(email="d2-alice@imut.edu.cn")
        bob = make_user(email="d2-bob@imut.edu.cn")
        for user in (alice, bob):
            resp = client.post(
                TEMPLATES,
                json={"name": "期刊 A", "style": _style()},
                headers=bearer(user),
            )
            assert resp.status_code == 201, resp.text
        assert len(client.get(TEMPLATES, headers=bearer(alice)).json()) == 1
        assert len(client.get(TEMPLATES, headers=bearer(bob)).json()) == 1


class TestLimit:
    def test_limit_is_twelve(self, client, make_user, bearer):
        """第 13 套报 409，且**不静默丢弃**。"""
        user = make_user(email="d2-limit@imut.edu.cn")
        for index in range(12):
            resp = client.post(
                TEMPLATES,
                json={"name": f"样式 {index}", "style": _style()},
                headers=bearer(user),
            )
            assert resp.status_code == 201, resp.text

        over = client.post(
            TEMPLATES,
            json={"name": "第 13 套", "style": _style()},
            headers=bearer(user),
        )
        assert over.status_code == 409
        assert over.json()["code"] == "TEMPLATE_LIMIT"
        # 12 套都还在（没有为了腾位置删掉最旧的一条）
        assert len(client.get(TEMPLATES, headers=bearer(user)).json()) == 12

    def test_overwrite_at_limit_still_works(self, client, make_user, bearer):
        """满了之后**覆盖已有的一条**是允许的 —— 上限管的是条数，不是写入。"""
        user = make_user(email="d2-limit-ow@imut.edu.cn")
        for index in range(12):
            client.post(
                TEMPLATES,
                json={"name": f"样式 {index}", "style": _style()},
                headers=bearer(user),
            )
        resp = client.post(
            TEMPLATES,
            json={"name": "样式 0", "style": _style(title_size=26)},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["style"]["title_size"] == 26


class TestOwnership:
    def test_other_user_cannot_read(self, client, make_user, bearer):
        owner = make_user(email="d2-own-a@imut.edu.cn")
        other = make_user(email="d2-own-b@imut.edu.cn")
        created = client.post(
            TEMPLATES,
            json={"name": "私有的", "style": _style()},
            headers=bearer(owner),
        ).json()
        # 列表里看不到（不是 404，列表就是空）
        assert client.get(TEMPLATES, headers=bearer(other)).json() == []
        # 但按 id 改 / 删都是 404
        patch = client.patch(
            f"{TEMPLATES}/{created['id']}",
            json={"name": "被改了"},
            headers=bearer(other),
        )
        assert patch.status_code == 404
        assert patch.json()["code"] == "TEMPLATE_NOT_FOUND"
        delete = client.delete(f"{TEMPLATES}/{created['id']}", headers=bearer(other))
        assert delete.status_code == 404

    def test_missing_id_404(self, client, make_user, bearer):
        user = make_user(email="d2-missing@imut.edu.cn")
        resp = client.delete(f"{TEMPLATES}/{uuid.uuid4()}", headers=bearer(user))
        assert resp.status_code == 404


class TestUpdate:
    def test_rename(self, client, make_user, bearer):
        user = make_user(email="d2-rename@imut.edu.cn")
        row = client.post(
            TEMPLATES,
            json={"name": "旧名", "style": _style()},
            headers=bearer(user),
        ).json()
        resp = client.patch(
            f"{TEMPLATES}/{row['id']}",
            json={"name": "新名"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "新名"
        # 样式没被顺手清掉
        assert resp.json()["style"]["title_size"] == 16

    def test_update_style_only(self, client, make_user, bearer):
        user = make_user(email="d2-style-only@imut.edu.cn")
        row = client.post(
            TEMPLATES,
            json={"name": "不改名", "style": _style()},
            headers=bearer(user),
        ).json()
        resp = client.patch(
            f"{TEMPLATES}/{row['id']}",
            json={"style": _style(line_width=5)},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "不改名"
        assert resp.json()["style"]["line_width"] == 5

    def test_rename_to_taken_name_409(self, client, make_user, bearer):
        """改成自己另一套的名字 → 409。

        这里**不能**像创建那样覆盖：用户的意图是「改这个的名字」，
        不是「合并两条」。静默覆盖会删掉另一套样式。
        """
        user = make_user(email="d2-clash@imut.edu.cn")
        client.post(
            TEMPLATES, json={"name": "甲", "style": _style()}, headers=bearer(user)
        )
        second = client.post(
            TEMPLATES, json={"name": "乙", "style": _style()}, headers=bearer(user)
        ).json()
        resp = client.patch(
            f"{TEMPLATES}/{second['id']}",
            json={"name": "甲"},
            headers=bearer(user),
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == "TEMPLATE_NAME_TAKEN"
        # 两条都还在
        assert len(client.get(TEMPLATES, headers=bearer(user)).json()) == 2


class TestValidation:
    def test_title_size_out_of_range_422(self, client, make_user, bearer):
        """绕过前端直接传 999 必须 422 —— 不能静默钳成 28。

        静默钳的后果：旧版前端存过 60、新版界面滑块停在 28，
        但图上标题按 60 画 —— 用户无法从界面看出问题。
        """
        user = make_user(email="d2-range@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "超范围", "style": _style(title_size=999)},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_negative_bar_width_422(self, client, make_user, bearer):
        user = make_user(email="d2-neg@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "负柱宽", "style": _style(bar_width=-1)},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_bad_ratio_422(self, client, make_user, bearer):
        user = make_user(email="d2-ratio@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "怪比例", "style": _style(ratio="21:9")},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_empty_name_422(self, client, make_user, bearer):
        user = make_user(email="d2-noname@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "", "style": _style()},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_whitespace_name_422(self, client, make_user, bearer):
        user = make_user(email="d2-blank@imut.edu.cn")
        resp = client.post(
            TEMPLATES,
            json={"name": "   ", "style": _style()},
            headers=bearer(user),
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "TEMPLATE_NAME_EMPTY"

    def test_name_is_trimmed(self, client, make_user, bearer):
        user = make_user(email="d2-trim@imut.edu.cn")
        row = client.post(
            TEMPLATES,
            json={"name": "  期刊 A  ", "style": _style()},
            headers=bearer(user),
        ).json()
        assert row["name"] == "期刊 A"

    def test_missing_field_422(self, client, make_user, bearer):
        """少一个字段就 422，不接受「补默认值」。

        补默认值会让「我以为存的是这套，其实丢了一项」变成静默行为。
        """
        user = make_user(email="d2-missing-field@imut.edu.cn")
        partial = {k: v for k, v in VALID_STYLE.items() if k != "line_width"}
        resp = client.post(
            TEMPLATES,
            json={"name": "缺字段", "style": partial},
            headers=bearer(user),
        )
        assert resp.status_code == 422


class TestDelete:
    def test_delete_then_gone(self, client, make_user, bearer):
        user = make_user(email="d2-del@imut.edu.cn")
        row = client.post(
            TEMPLATES, json={"name": "要删的", "style": _style()}, headers=bearer(user)
        ).json()
        assert (
            client.delete(f"{TEMPLATES}/{row['id']}", headers=bearer(user)).status_code
            == 204
        )
        assert client.get(TEMPLATES, headers=bearer(user)).json() == []

    def test_delete_frees_a_slot(self, client, make_user, bearer):
        """删一条之后能再存一条 —— 上限不是「一次性额度」。"""
        user = make_user(email="d2-slot@imut.edu.cn")
        ids = []
        for index in range(12):
            ids.append(
                client.post(
                    TEMPLATES,
                    json={"name": f"样式 {index}", "style": _style()},
                    headers=bearer(user),
                ).json()["id"]
            )
        client.delete(f"{TEMPLATES}/{ids[0]}", headers=bearer(user))
        resp = client.post(
            TEMPLATES,
            json={"name": "新的", "style": _style()},
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text


class TestServiceRoundTrip:
    def test_style_survives_round_trip_exactly(self, client, make_user, bearer):
        """12 个字段逐个回读，一个都不能漂。

        典型漂移是「bool 变 str」「枚举被写成默认值」—— 都表现为
        「套用了模板但图没变」，而接口 200。
        """
        user = make_user(email="d2-round@imut.edu.cn")
        style = _style(
            title_size=24,
            axis_font_size=15,
            palette_index=3,
            legend_pos="right",
            show_label=True,
            show_grid_x=True,
            show_grid_y=False,
            bar_width=34,
            line_width=5,
            smooth=True,
            area=True,
            ratio="1:1",
        )
        client.post(
            TEMPLATES, json={"name": "全改", "style": style}, headers=bearer(user)
        )
        rows = client.get(TEMPLATES, headers=bearer(user)).json()
        assert rows[0]["style"] == style
