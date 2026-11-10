"""成果展示与 PPT（菜单 #11）测试。

重点覆盖：
1. **PPT 真的能生成** —— 不是返回一个空字节流，而是能被 python-pptx 重新打开、
   且页数、标题都符合预期；
2. **没成果不给空文件** —— 导出必须 400；
3. **库没装时明说** —— 用 monkeypatch 模拟 ImportError，验证返回 503 而非假装成功；
4. **策展语义** —— 排序、进 PPT 开关、按类型分组。
"""

from __future__ import annotations

import io
import uuid

import pytest

from app.models.user import UserRole


class TestCrud:
    """成果增删改查。"""

    def test_create_achievement(self, client, make_user, bearer):
        user = make_user()
        resp = client.post(
            "/api/v1/achievements",
            json={
                "kind": "paper",
                "title": "激光选区熔化孔隙率控制研究",
                "description": "已投稿《材料工程》",
                "highlights": [
                    {"label": "抗拉强度", "value": "420 MPa", "source": "本次实验"},
                    {"label": "孔隙率", "value": "0.8%"},
                ],
            },
            headers=bearer(user),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["kind"] == "paper"
        assert data["kind_label"] == "论文"
        assert len(data["highlights"]) == 2
        assert data["source_kind"] == "manual"
        assert data["include_in_ppt"] is True

    def test_linked_source_kind(self, client, make_user, bearer):
        """引用了已有记录时 source_kind 应为 linked，便于区分手填还是引用。"""
        user = make_user()
        draft_id = client.post(
            "/api/v1/papers", json={"title": "关联论文"}, headers=bearer(user)
        ).json()["id"]
        resp = client.post(
            "/api/v1/achievements",
            json={
                "kind": "paper",
                "title": "关联成果",
                "paper_draft_id": draft_id,
            },
            headers=bearer(user),
        )
        assert resp.status_code == 201
        assert resp.json()["source_kind"] == "linked"

    def test_list_only_own(self, client, make_user, bearer):
        alice = make_user(email="aa@imut.edu.cn")
        bob = make_user(email="ab@imut.edu.cn")
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "Alice 成果"},
            headers=bearer(alice),
        )
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "Bob 成果"},
            headers=bearer(bob),
        )
        items = client.get("/api/v1/achievements", headers=bearer(alice)).json()
        assert len(items) == 1
        assert items[0]["title"] == "Alice 成果"

    def test_filter_by_kind(self, client, make_user, bearer):
        user = make_user()
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "论文成果"},
            headers=bearer(user),
        )
        client.post(
            "/api/v1/achievements",
            json={"kind": "figure", "title": "图表成果"},
            headers=bearer(user),
        )
        papers = client.get(
            "/api/v1/achievements?kind=paper", headers=bearer(user)
        ).json()
        assert len(papers) == 1
        assert papers[0]["kind"] == "paper"

    def test_update_and_delete(self, client, make_user, bearer):
        user = make_user()
        aid = client.post(
            "/api/v1/achievements",
            json={"kind": "other", "title": "原标题"},
            headers=bearer(user),
        ).json()["id"]

        resp = client.patch(
            f"/api/v1/achievements/{aid}",
            json={"title": "新标题", "include_in_ppt": False},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        assert resp.json()["title"] == "新标题"
        assert resp.json()["include_in_ppt"] is False

        assert client.delete(
            f"/api/v1/achievements/{aid}", headers=bearer(user)
        ).status_code == 204
        assert client.get(
            f"/api/v1/achievements/{aid}", headers=bearer(user)
        ).status_code == 404

    def test_other_user_404(self, client, make_user, bearer):
        alice = make_user(email="xa@imut.edu.cn")
        bob = make_user(email="xb@imut.edu.cn")
        aid = client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "私密成果"},
            headers=bearer(alice),
        ).json()["id"]

        assert client.get(
            f"/api/v1/achievements/{aid}", headers=bearer(bob)
        ).status_code == 404
        assert client.patch(
            f"/api/v1/achievements/{aid}", json={"title": "篡改"}, headers=bearer(bob)
        ).status_code == 404
        assert client.delete(
            f"/api/v1/achievements/{aid}", headers=bearer(bob)
        ).status_code == 404


class TestBoard:
    """看板分组。"""

    def test_empty_board_lists_all_kinds(self, client, make_user, bearer):
        """没有成果时，所有类型都应在 empty_kinds 里提示去添加。"""
        user = make_user()
        data = client.get("/api/v1/achievements/board", headers=bearer(user)).json()
        assert data["total"] == 0
        assert len(data["groups"]) == 0
        assert len(data["empty_kinds"]) == 7  # 七种类型全空

    def test_board_groups_by_kind(self, client, make_user, bearer):
        user = make_user()
        for kind, title in [("paper", "论文A"), ("paper", "论文B"), ("figure", "图A")]:
            client.post(
                "/api/v1/achievements",
                json={"kind": kind, "title": title},
                headers=bearer(user),
            )
        data = client.get("/api/v1/achievements/board", headers=bearer(user)).json()
        assert data["total"] == 3
        groups = {g["kind"]: g for g in data["groups"]}
        assert groups["paper"]["count"] == 2
        assert groups["figure"]["count"] == 1
        # 论文类型有数据后不该再出现在 empty_kinds
        assert "paper" not in [e["kind"] for e in data["empty_kinds"]]

    def test_ppt_count(self, client, make_user, bearer):
        user = make_user()
        for i, flag in enumerate([True, True, False]):
            client.post(
                "/api/v1/achievements",
                json={"kind": "paper", "title": f"P{i}", "include_in_ppt": flag},
                headers=bearer(user),
            )
        data = client.get("/api/v1/achievements/board", headers=bearer(user)).json()
        assert data["ppt_count"] == 2

    def test_reorder(self, client, make_user, bearer):
        user = make_user()
        ids = []
        for i in range(3):
            ids.append(
                client.post(
                    "/api/v1/achievements",
                    json={"kind": "paper", "title": f"顺序{i}"},
                    headers=bearer(user),
                ).json()["id"]
            )
        # 倒序提交
        new_order = [ids[2], ids[0], ids[1]]
        resp = client.post(
            "/api/v1/achievements/reorder", json=new_order, headers=bearer(user)
        )
        assert resp.status_code == 200
        assert resp.json()["updated"] == 3

        items = client.get("/api/v1/achievements", headers=bearer(user)).json()
        assert [i["id"] for i in items] == new_order


class TestPptExport:
    """PPT 导出。"""

    def _seed(self, client, user, bearer, n=2, include=True):
        for i in range(n):
            client.post(
                "/api/v1/achievements",
                json={
                    "kind": "paper" if i % 2 == 0 else "experiment",
                    "title": f"成果 {i}",
                    "description": f"第 {i} 项成果的说明",
                    "highlights": [{"label": "指标", "value": f"{i * 100} MPa"}],
                    "include_in_ppt": include,
                },
                headers=bearer(user),
            )

    def test_availability_reports_installed(self, client, make_user, bearer):
        user = make_user()
        data = client.get(
            "/api/v1/achievements/ppt/availability", headers=bearer(user)
        ).json()
        # 本环境已装 python-pptx，应当可用
        assert data["available"] is True
        assert data["reason"] == ""
        assert data["candidate_count"] == 0

    def test_availability_counts_candidates(self, client, make_user, bearer):
        user = make_user()
        self._seed(client, user, bearer, n=3, include=True)
        data = client.get(
            "/api/v1/achievements/ppt/availability", headers=bearer(user)
        ).json()
        assert data["candidate_count"] == 3

    def test_export_produces_valid_pptx(self, client, make_user, bearer):
        """关键测试：导出的字节流必须能被 python-pptx 重新打开，且内容对得上。"""
        from pptx import Presentation

        user = make_user()
        self._seed(client, user, bearer, n=3)

        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "组会汇报", "subtitle": "第 8 周"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        assert (
            "presentationml.presentation"
            in resp.headers["content-type"]
        )
        assert "attachment" in resp.headers["content-disposition"]

        content = resp.content
        assert len(content) > 5000, "PPT 文件过小，可能没真正写入内容"

        # 用 python-pptx 反解，确认结构真实存在
        prs = Presentation(io.BytesIO(content))
        assert len(prs.slides) >= 4, "封面 + 2 个类型分隔页 + 3 条成果明细，至少 4 页"

        # 封面标题
        first_slide_texts = [
            shape.text
            for shape in prs.slides[0].shapes
            if shape.has_text_frame and shape.text.strip()
        ]
        assert "组会汇报" in first_slide_texts

        # 全部页面里应能找到成果标题
        all_text = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    all_text.append(shape.text)
        joined = "\n".join(all_text)
        assert "成果 0" in joined
        assert "成果 1" in joined
        assert "成果 2" in joined
        # 关键数据点也要进去
        assert "0 MPa" in joined or "指标" in joined

    def test_export_respects_include_flag(self, client, make_user, bearer):
        from pptx import Presentation

        user = make_user()
        # 1 条进 PPT，1 条不进
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "进PPT的", "include_in_ppt": True},
            headers=bearer(user),
        )
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "不进PPT的", "include_in_ppt": False},
            headers=bearer(user),
        )

        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "测试", "only_include_in_ppt": True},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        prs = Presentation(io.BytesIO(resp.content))
        text = "\n".join(
            shape.text
            for slide in prs.slides
            for shape in slide.shapes
            if shape.has_text_frame
        )
        assert "进PPT的" in text
        assert "不进PPT的" not in text

    def test_export_refuses_when_empty(self, client, make_user, bearer):
        """没有可导成果时必须 400，不能给一个只有封面的空文件。"""
        user = make_user()
        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "空汇报"},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "NO_ACHIEVEMENT_TO_EXPORT"

    def test_export_refuses_when_all_excluded(self, client, make_user, bearer):
        """有成果但全都没勾选进 PPT 时，同样拒绝，并提示可以取消限制。"""
        user = make_user()
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "不进的", "include_in_ppt": False},
            headers=bearer(user),
        )
        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "x", "only_include_in_ppt": True},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["total_achievements"] == 1

    def test_export_not_installed_returns_503(self, client, make_user, bearer, monkeypatch):
        """模拟 python-pptx 没装：必须 503 并给安装命令，不能假装成功。"""
        import builtins

        real_import = builtins.__import__

        def _fake_import(name, *args, **kwargs):
            if name == "pptx":
                raise ImportError("No module named 'pptx'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _fake_import)

        user = make_user()
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "有成果"},
            headers=bearer(user),
        )
        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "x"},
            headers=bearer(user),
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "PPTX_NOT_INSTALLED"
        assert "pip install" in resp.json()["detail"]["how_to_fix"]

    def test_filename_encoded_for_chinese(self, client, make_user, bearer):
        """中文文件名要用 RFC 5987 编码，否则部分浏览器下载乱码。"""
        user = make_user()
        self._seed(client, user, bearer, n=1)
        resp = client.post(
            "/api/v1/achievements/ppt/export",
            json={"title": "材料学院组会汇报"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        disposition = resp.headers["content-disposition"]
        assert "filename*=UTF-8''" in disposition
        assert ".pptx" in disposition


class TestPermission:
    """权限边界。"""

    def test_admin_sees_all(self, client, make_user, bearer):
        member = make_user(email="mm2@imut.edu.cn")
        admin = make_user(email="ad2@imut.edu.cn", role=UserRole.admin)
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "会员成果"},
            headers=bearer(member),
        )
        items = client.get("/api/v1/achievements", headers=bearer(admin)).json()
        assert len(items) == 1

    @pytest.mark.parametrize(
        "method,path",
        [
            ("get", "/api/v1/achievements"),
            ("post", "/api/v1/achievements"),
            ("get", "/api/v1/achievements/board"),
            ("get", "/api/v1/achievements/ppt/availability"),
            ("get", f"/api/v1/achievements/{uuid.uuid4()}"),
        ],
    )
    def test_requires_auth(self, client, method, path):
        assert getattr(client, method)(path).status_code == 401
