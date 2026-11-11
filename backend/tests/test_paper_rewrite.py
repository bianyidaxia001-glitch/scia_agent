"""选中段落改写（C03）测试。

三件必须钉住的事：

1. **四种模式都能用**，且各自的指令不同 —— 验收标准之一。缩写的指令要明确
   要求压长度、扩写要明确要求展开，模式之间不能共用同一段提示词（否则界面上
   四个按钮实际是一个功能）。
2. **不落库**。这是本功能最关键的设计：改写只出候选，`section.content` 与
   `revision` 一个字节都不能变。否则用户丢掉不满意的结果时，原文已经被覆盖。
3. **不编造**。改写最容易顺手加料的地方是补数据、补文献。用 `added_content`
   把模型的自我申报带出来，并在 notice 里提示逐句核对。

大模型全部 monkeypatch 掉，不出网。
"""

from __future__ import annotations

import pytest

from app.services.llm_json import LLMJsonError


@pytest.fixture
def stub_rewrite(monkeypatch):
    """可编程的改写假实现，记录每次调用的指令，便于断言模式差异。"""

    calls: list[dict] = []

    def _install(
        rewritten: str = "改写后的段落。",
        note: str = "按原意调整了表达",
        added: bool = False,
    ):
        def _fake(*, instruction, payload, schema, client=None, temperature=0.2,
                  allow_repair=True):
            calls.append(
                {"instruction": instruction, "payload": payload, "schema": schema}
            )
            return (
                {"rewritten": rewritten, "added_content": added, "note": note},
                "stub-model-v1",
            )

        monkeypatch.setattr("app.services.paper.extract_structured", _fake)
        return calls

    _install.calls = calls
    _install.set_error = lambda kind: monkeypatch.setattr(
        "app.services.paper.extract_structured",
        lambda **kw: (_ for _ in ()).throw(LLMJsonError("模型不可用", kind=kind)),
    )
    return _install


@pytest.fixture
def draft(client, make_user, bearer):
    """一篇草稿，用于校验归属。"""
    user = make_user()
    resp = client.post(
        "/api/v1/papers",
        json={"title": "激光粉末床熔融工艺参数研究"},
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text
    return user, resp.json()


ORIGINAL = "我们用激光打了试样，孔隙挺多的，说明参数没调好。"


class TestRewriteModes:
    """四种模式都能用，且指令各不相同。"""

    @pytest.mark.parametrize("mode", ["polish", "shorten", "expand", "academic"])
    def test_each_mode_returns_result(self, client, bearer, draft, stub_rewrite, mode):
        """验收标准：四种模式都能用。"""
        stub_rewrite(rewritten=f"{mode} 的结果")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": mode},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["rewritten"] == f"{mode} 的结果"
        assert body["mode"] == mode
        assert body["original"] == ORIGINAL
        assert body["model"] == "stub-model-v1"

    def test_shorten_instruction_asks_for_shorter(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "shorten"},
            headers=bearer(user),
        )
        assert "缩写" in calls[0]["instruction"]
        assert "60%" in calls[0]["instruction"]

    def test_expand_instruction_asks_for_longer(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "expand"},
            headers=bearer(user),
        )
        assert "扩写" in calls[0]["instruction"]
        # 扩写必须额外声明「只能补衔接不能补事实」，否则模型会拿扩写当借口编数据
        assert "不允许补实验数据" in calls[0]["instruction"]

    def test_academic_instruction_targets_tone(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "academic"},
            headers=bearer(user),
        )
        assert "学术" in calls[0]["instruction"]
        assert "口语" in calls[0]["instruction"]

    def test_each_mode_prompt_is_distinct(self, client, bearer, draft, stub_rewrite):
        """四个按钮不能共用同一段提示词，否则界面上是假的四种模式。"""
        calls = stub_rewrite()  # 一次装好，四次请求都记在同一个 calls 里
        user, data = draft
        prompts = []
        for mode in ["polish", "shorten", "expand", "academic"]:
            client.post(
                f"/api/v1/papers/{data['id']}/rewrite",
                json={"text": ORIGINAL, "mode": mode},
                headers=bearer(user),
            )
            prompts.append(calls[-1]["instruction"])
        assert len(calls) == 4
        assert len(set(prompts)) == 4


class TestNoFabrication:
    """改写不得引入原文没有的事实。"""

    def test_common_rules_forbid_new_facts(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        brief = calls[0]["instruction"]
        assert "不得引入原文没有的事实" in brief
        # 引用标记必须原样保留，否则编号会错位到参考文献章
        assert "[3]" in brief or "引用标记" in brief

    def test_added_content_is_surfaced(self, client, bearer, draft, stub_rewrite):
        """模型自称加料时必须如实带出来，并在 notice 里提示核对。"""
        stub_rewrite(rewritten="扩写后的段落。", added=True, note="补了一句过渡")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "expand"},
            headers=bearer(user),
        )
        body = resp.json()
        assert body["added_content"] is True
        assert "逐句核对" in body["notice"]

    def test_no_added_flag_keeps_notice_clean(self, client, bearer, draft, stub_rewrite):
        stub_rewrite(added=False)
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert "逐句核对" not in resp.json()["notice"]


class TestNoticeHonesty:
    """字数变化要如实说，缩水了更要提醒。"""

    def test_shorten_reports_lost_chars(self, client, bearer, draft, stub_rewrite):
        stub_rewrite(rewritten="激光试样孔隙多。")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "shorten"},
            headers=bearer(user),
        )
        body = resp.json()
        assert body["char_delta"] < 0
        assert "少" in body["notice"]
        assert "关键数据" in body["notice"]

    def test_expand_reports_added_chars(self, client, bearer, draft, stub_rewrite):
        stub_rewrite(rewritten="我们把激光参数做了系统调整，" + ORIGINAL + "以上判断基于单次试验。")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "expand"},
            headers=bearer(user),
        )
        body = resp.json()
        assert body["char_delta"] > 0
        assert "多" in body["notice"]
        assert "不含新事实" in body["notice"]

    def test_char_delta_matches_actual_lengths(self, client, bearer, draft, stub_rewrite):
        stub_rewrite(rewritten="短。")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "shorten"},
            headers=bearer(user),
        )
        body = resp.json()
        assert body["char_delta"] == len("短。") - len(ORIGINAL)

    def test_note_trailing_period_does_not_double(self, client, bearer, draft, stub_rewrite):
        """模型说明自带句号时不能拼出「。。」—— 实测 deepseek-flash 会这样返回。"""
        stub_rewrite(rewritten="改写结果。", note="统一了术语。")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        notice = resp.json()["notice"]
        assert "。。" not in notice
        assert notice.endswith("。")
        assert "统一了术语" in notice


class TestDoesNotPersist:
    """不落库：这是本功能最重要的设计约束。"""

    def test_section_content_untouched(self, client, bearer, draft, stub_rewrite):
        stub_rewrite(rewritten="模型写的完全不同的内容。" * 5)
        user, data = draft
        headers = bearer(user)
        paper_id = data["id"]

        # 先给引言章写点正文，才能验证「改写不会覆盖它」
        sections = client.get(f"/api/v1/papers/{paper_id}/sections", headers=headers).json()
        target = next(s for s in sections if s["section_kind"] == "introduction")
        put = client.put(
            f"/api/v1/papers/sections/{target['id']}",
            json={"content": "这是用户自己写的引言原文。"},
            headers=headers,
        )
        assert put.status_code == 200, put.text
        revision_after_put = put.json()["revision"]

        resp = client.post(
            f"/api/v1/papers/{paper_id}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=headers,
        )
        assert resp.status_code == 200

        # 改写之后再读：正文与版本号都必须分毫不动
        after = client.get(
            f"/api/v1/papers/sections/{target['id']}", headers=headers
        ).json()
        assert after["content"] == "这是用户自己写的引言原文。", "改写不应覆盖正文"
        assert after["revision"] == revision_after_put, "改写不应让版本号增长"

    def test_rewrite_does_not_require_section_kind(self, client, bearer, draft, stub_rewrite):
        """改写是「一段话」，不绑定章节 —— 用户可以在任意章节里选中任意一段。"""
        stub_rewrite()
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 200
        assert "section_kind" not in resp.json()


class TestValidation:
    """输入校验。"""

    def test_empty_text_rejected(self, client, bearer, draft, stub_rewrite):
        stub_rewrite()
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": "", "mode": "polish"},
            headers=bearer(user),
        )
        # min_length=1 由 pydantic 拦，返回 422
        assert resp.status_code == 422

    def test_whitespace_only_rejected(self, client, bearer, draft, stub_rewrite):
        stub_rewrite()
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": "   \n\t  ", "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "REWRITE_EMPTY_TEXT"

    def test_too_long_text_rejected(self, client, bearer, draft, stub_rewrite):
        """单段上限 4000 字：整章改写走「生成这一章」，不是这里。"""
        stub_rewrite()
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": "字" * 4001, "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_unknown_mode_rejected(self, client, bearer, draft, stub_rewrite):
        stub_rewrite()
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "translate"},
            headers=bearer(user),
        )
        assert resp.status_code == 422

    def test_other_users_draft_is_404(self, client, make_user, bearer, stub_rewrite):
        """拿别人的 draft_id 不能白嫖算力，且不暴露草稿存在性。"""
        stub_rewrite()
        owner = make_user(email="owner@imut.edu.cn")
        intruder = make_user(email="intruder@imut.edu.cn")
        resp = client.post(
            "/api/v1/papers",
            json={"title": "别人的论文"},
            headers=bearer(owner),
        )
        paper_id = resp.json()["id"]

        resp = client.post(
            f"/api/v1/papers/{paper_id}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(intruder),
        )
        assert resp.status_code == 404


class TestLLMFailures:
    """模型不可用时明确报错，不返回空内容冒充成功。"""

    def test_not_configured_503(self, client, bearer, draft, stub_rewrite):
        stub_rewrite.set_error("not_configured")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "LLM_NOT_CONFIGURED"

    def test_network_error_504(self, client, bearer, draft, stub_rewrite):
        stub_rewrite.set_error("network")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 504

    def test_empty_rewritten_is_502(self, client, bearer, draft, stub_rewrite):
        """模型返回了 schema 但 rewritten 为空 —— 不能当成功返回。"""
        stub_rewrite(rewritten="   ")
        user, data = draft
        resp = client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert resp.status_code == 502
        assert resp.json()["code"] == "LLM_EMPTY_BODY"


class TestContextPassing:
    """可选的章节上下文只用于判断语气，不作为改写对象。"""

    def test_context_included_when_given(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={
                "text": ORIGINAL,
                "mode": "academic",
                "context": "本章讨论激光功率对致密度的影响。",
            },
            headers=bearer(user),
        )
        payload = calls[0]["payload"]
        joined = str(payload)
        assert "仅用于判断语气" in joined

    def test_no_context_by_default(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish"},
            headers=bearer(user),
        )
        assert "仅用于判断语气" not in str(calls[0]["payload"])

    def test_instruction_appended(self, client, bearer, draft, stub_rewrite):
        calls = stub_rewrite()
        user, data = draft
        client.post(
            f"/api/v1/papers/{data['id']}/rewrite",
            json={"text": ORIGINAL, "mode": "polish", "instruction": "保留 [3] 引用标记"},
            headers=bearer(user),
        )
        assert "作者额外要求" in calls[0]["instruction"]
        assert "保留 [3] 引用标记" in calls[0]["instruction"]
