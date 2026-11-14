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


# ==================== AC-01 组会讲解稿 ====================
#
# 这一块的测试重点不是「模型输出好不好」（那没法断言），
# 而是**我们自己的三条承诺**：
# 1. 没有成果时必须拒绝，不能生成一篇空话稿；
# 2. 喂给模型的材料里不许出现实现细节（figure_key / 文件路径），
#    否则模型会开始描述文件路径；
# 3. 时长估算 = 字数 / 220，且不数空白字符 —— 用户的发言时间是按这个排的。


class TestScript:
    SCRIPT = "/api/v1/achievements/script"

    @staticmethod
    def _stub(monkeypatch, payload: dict):
        """替换 extract_structured，记录被喂进去的 payload。"""
        from app.services import achievement_script

        captured: dict = {}

        def _fake(**kwargs):
            captured.update(kwargs)
            return payload, "stub-model"

        monkeypatch.setattr(achievement_script, "extract_structured", _fake)
        return captured

    def test_requires_auth(self, client):
        assert client.post(self.SCRIPT, json={}).status_code == 401

    def test_rejects_when_no_achievements(self, client, make_user, bearer):
        """一项成果都没有时 400，且不调用模型。

        这条守的是「不产出空话」——如果放过去，模型会写一篇
        「本次工作围绕……展开」的通稿，用户拿到手才发现没有内容。
        """
        from app.services import achievement_script

        called = {"n": 0}

        def _boom(**kwargs):
            called["n"] += 1
            return {"script": "不该被调用"}, "x"

        import pytest as _pytest

        monkeypatch = _pytest.MonkeyPatch()
        monkeypatch.setattr(achievement_script, "extract_structured", _boom)
        try:
            user = make_user(email="script-empty@imut.edu.cn")
            resp = client.post(self.SCRIPT, json={}, headers=bearer(user))
        finally:
            monkeypatch.undo()

        assert resp.status_code == 400, resp.text
        assert called["n"] == 0, "没有素材时不该调用模型"

    def test_generates_script_with_metrics(
        self, client, make_user, bearer, monkeypatch
    ):
        user = make_user(email="script-ok@imut.edu.cn")
        client.post(
            "/api/v1/achievements",
            json={
                "kind": "experiment",
                "title": "LPBF 致密度试验",
                "description": "200W / 800mm/s 下测得致密度 99.2%",
                "highlights": [{"label": "致密度", "value": "99.2%", "source": "本次实验"}],
            },
            headers=bearer(user),
        )

        script_text = "我们这次做的是 LPBF 致密度试验。\n在 200 W、800 mm/s 下，致密度达到 99.2%。"
        self._stub(monkeypatch, {
            "script": script_text,
            "highlights": ["致密度试验", "工艺窗口"],
            "opening": "今天汇报一下最近的实验进展。",
        })

        resp = client.post(self.SCRIPT, json={}, headers=bearer(user))

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["script"] == script_text
        assert body["highlights"] == ["致密度试验", "工艺窗口"]
        assert body["opening"].startswith("今天汇报")
        assert body["model"] == "stub-model"
        assert body["covered_count"] == 1
        # 非空白字符数：换行不占说话时间，不该算进去
        expected_chars = len("".join(script_text.split()))
        assert body["char_count"] == expected_chars
        assert body["estimated_minutes"] == round(expected_chars / 220, 1)
        # 免责标注必须存在，前端要展示
        assert body["disclaimer"]

    def test_material_excludes_implementation_details(
        self, client, make_user, bearer, monkeypatch
    ):
        """喂给模型的材料不能带 figure_key / 文件路径这类实现细节。

        模型看到路径就会在稿子里念「这张图存在 xxx.png 里」。
        """
        user = make_user(email="script-material@imut.edu.cn")
        client.post(
            "/api/v1/achievements",
            json={
                "kind": "figure",
                "title": "工艺窗口热力图",
                "description": "致密度随功率与扫描速度的变化",
                "figure_key": "experiment-figures/abc/def/ghi.png",
            },
            headers=bearer(user),
        )

        captured = self._stub(monkeypatch, {"script": "稿子", "highlights": []})
        client.post(self.SCRIPT, json={}, headers=bearer(user))

        payload = captured["payload"]
        dumped = str(payload)
        assert "experiment-figures" not in dumped
        assert ".png" not in dumped
        # 该有的仍在
        assert "工艺窗口热力图" in dumped
        assert "致密度随功率与扫描速度的变化" in dumped

    def test_only_include_in_ppt_filters(self, client, make_user, bearer, monkeypatch):
        """only_include_in_ppt=true 时只讲标记过的成果。"""
        user = make_user(email="script-ppt@imut.edu.cn")
        for title, in_ppt in (("进 PPT 的成果", True), ("不进 PPT 的成果", False)):
            client.post(
                "/api/v1/achievements",
                json={"kind": "paper", "title": title, "include_in_ppt": in_ppt},
                headers=bearer(user),
            )

        captured = self._stub(monkeypatch, {"script": "稿子", "highlights": []})
        resp = client.post(
            self.SCRIPT, json={"only_include_in_ppt": True}, headers=bearer(user)
        )

        assert resp.status_code == 200, resp.text
        dumped = str(captured["payload"])
        assert "进 PPT 的成果" in dumped
        assert "不进 PPT 的成果" not in dumped

    def test_model_not_configured_returns_503(
        self, client, make_user, bearer, monkeypatch
    ):
        from app.services import achievement_script
        from app.services.llm_json import LLMJsonError

        user = make_user(email="script-503@imut.edu.cn")
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "某论文"},
            headers=bearer(user),
        )

        def _raise(**kwargs):
            raise LLMJsonError("未配置", kind="not_configured")

        monkeypatch.setattr(achievement_script, "extract_structured", _raise)

        resp = client.post(self.SCRIPT, json={}, headers=bearer(user))

        assert resp.status_code == 503, resp.text


class TestScriptPureFunctions:
    """不经过接口的纯函数测试。"""

    def test_estimate_minutes_ignores_whitespace(self):
        from app.services.achievement_script import estimate_minutes

        # 220 个非空白字符应恰好 1 分钟
        text = "字" * 220
        assert estimate_minutes(text) == 1.0
        # 加换行和空格不该变长
        assert estimate_minutes("字" * 110 + "\n\n   " + "字" * 110) == 1.0

    def test_build_material_truncates_and_caps(self):
        from app.services.achievement_script import MAX_ITEMS, build_material

        items = [
            {
                "kind": "paper",
                "kind_label": "论文",
                "title": f"论文{i}",
                "description": "说" * 1000,
                "highlights": [{"label": "指标", "value": "1", "source": "实验"}],
            }
            for i in range(MAX_ITEMS + 5)
        ]

        material = build_material(items)

        assert len(material) == MAX_ITEMS
        # 说明被截断，避免单条挤占上下文
        assert len(material[0]["说明"]) <= 400
        assert material[0]["类型"] == "论文"
        assert "指标:1（出处：实验）" in material[0]["关键指标"]

    def test_build_material_skips_bad_highlights(self):
        """highlights 里混了非字典项时跳过，不整条崩。"""
        from app.services.achievement_script import build_material

        material = build_material([
            {
                "kind": "figure",
                "title": "图",
                "description": "",
                "highlights": ["坏数据", {"label": "好", "value": "1"}],
            }
        ])

        assert material[0]["关键指标"] == ["好:1"]


class TestScriptOpeningDedup:
    """开场句不能既在「开场」框显示、又在正文里重复出现。

    模型会把 opening 那句话同时写进 script 的第一段。前端两处都渲染，
    用户照读时开场白会念两遍。这里钉死「剥掉」的行为。
    """

    SCRIPT = "/api/v1/achievements/script"

    @staticmethod
    def _run(client, make_user, bearer, monkeypatch, payload: dict) -> dict:
        from app.services import achievement_script

        user = make_user(email=f"dedup-{uuid.uuid4().hex[:8]}@imut.edu.cn")
        client.post(
            "/api/v1/achievements",
            json={"kind": "paper", "title": "某论文"},
            headers=bearer(user),
        )
        monkeypatch.setattr(
            achievement_script,
            "extract_structured",
            lambda **kwargs: (payload, "stub-model"),
        )
        resp = client.post(TestScriptOpeningDedup.SCRIPT, json={}, headers=bearer(user))
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_opening_removed_from_script_head(
        self, client, make_user, bearer, monkeypatch
    ):
        opening = "各位老师同学好，我汇报一下这阶段的进展。"
        body = self._run(
            client, make_user, bearer, monkeypatch,
            {
                "script": opening + "先说背景，孔隙缺陷是常见问题。\n第二段内容。",
                "highlights": [],
                "opening": opening,
            },
        )

        assert body["opening"] == opening
        # 正文里不能再出现一次
        assert not body["script"].startswith(opening)
        assert body["script"].startswith("先说背景")
        assert "第二段内容" in body["script"]

    def test_no_opening_leaves_script_untouched(
        self, client, make_user, bearer, monkeypatch
    ):
        """模型没给 opening 时，正文原样返回，不能被误改。"""
        script = "第一段。\n第二段。"
        body = self._run(
            client, make_user, bearer, monkeypatch,
            {"script": script, "highlights": [], "opening": ""},
        )

        assert body["opening"] == ""
        assert body["script"] == script

    def test_opening_not_in_script_is_kept_as_is(
        self, client, make_user, bearer, monkeypatch
    ):
        """opening 与正文首句不同（模型自己改写过）时，正文不该被切。"""
        script = "这次汇报分三部分。\n第一部分是综述。"
        body = self._run(
            client, make_user, bearer, monkeypatch,
            {"script": script, "highlights": [], "opening": "大家好。"},
        )

        assert body["script"] == script
