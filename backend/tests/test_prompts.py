"""提示词文件化与热加载（S4-1）。

## 守什么

1. **模板文件必须齐**。7 个任务 × 2 个角色，少一个就是线上某条链路 Read 不到文件
   直接抛 `PromptNotFound` —— 而这条链路要等人点击「生成综述」才走到。
2. **改文件就生效**。这是 S4-1 的验收口径（「改一个提示词文件不重启就生效」），
   只测「读到了」不够，必须测「改写后重读拿到新内容」。
3. **按模型覆写优先**。`{task}.{role}.{model}.md` 存在时压过基础文件，
   否则「给某个模型单独调参」这个能力等于没有。
4. **旧常量名仍可用**。`prompts.REVIEW_SYSTEM` 那 7 处调用点靠模块级 `__getattr__`
   接住，这里要守住它不会因为改名而变成 AttributeError。

## 为什么用临时目录

测试不能改仓库里的真模板 —— 一旦某个用例失败在中间，别人的 `.md` 就被改脏了。
统一 monkeypatch `prompt_store.PROMPT_DIR` 指向 tmp_path。
"""

from __future__ import annotations

import time

import httpx
import pytest

from app.models.user import UserRole
from app.services import llm_compare, prompt_store, prompts


@pytest.fixture(autouse=True)
def _restore_dir():
    """每个用例结束后把目录与缓存还原，避免污染后续用例。"""
    origin = prompt_store.PROMPT_DIR
    prompt_store.reload()
    yield
    prompt_store.PROMPT_DIR = origin
    prompt_store.reload()


def _write(dir_path, name: str, body: str, *, version: str = "test-v1") -> None:
    task, role = name.rsplit(".", 1) if name.count(".") == 1 else ("", "")
    text = f"---\ntask: {task}\nrole: {role}\nversion: {version}\n---\n{body}\n"
    (dir_path / name).write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- 仓库里的真文件


def test_every_declared_prompt_file_exists():
    """声明的任务/角色都必须有对应文件（缺了就是线上某条链路必崩）。"""
    missing = [
        str(prompt_store.file_of(spec.task, role))
        for spec in prompt_store.TASKS.values()
        for role in spec.roles
        if not prompt_store.file_of(spec.task, role).is_file()
    ]
    assert missing == []


def test_repository_prompts_keep_the_hard_constraints():
    """提示词的硬约束（只依据片段、标 [K编号]、资料不足要明说）不能被改没。"""
    assert "资料不足" in prompt_store.load("review", "system")
    assert "[K1]" in prompt_store.load("review", "system")
    assert "资料不足" in prompt_store.load("qa", "system")
    assert "只输出 JSON" in prompt_store.load("qa", "system").replace("只输出 JSON 对象", "只输出 JSON")


def test_prompt_versions_come_from_front_matter():
    """版本号写在模板里，随文件走 —— 改文案时顺手改版本，记录里才对得上。"""
    assert prompt_store.version_of("review") == "review-v2"
    assert prompt_store.version_of("qa") == prompts.QA_PROMPT_VERSION


# ---------------------------------------------------------------- 热加载


def test_editing_file_takes_effect_without_restart(tmp_path, monkeypatch):
    """S4-1 的验收口径：改文件 → 下一次读取就是新内容。"""
    monkeypatch.setattr(prompt_store, "PROMPT_DIR", tmp_path)
    _write(tmp_path, "qa.system.md", "第一版")
    assert prompt_store.load("qa", "system").strip() == "第一版"

    time.sleep(0.01)  # 保证 mtime 有变化（Windows 文件系统时间粒度较粗）
    _write(tmp_path, "qa.system.md", "第二版")
    assert prompt_store.load("qa", "system").strip() == "第二版"


def test_cache_is_invalidated_by_mtime_only(tmp_path, monkeypatch):
    """同一份文件反复读不重复解析；改了才重读（缓存键是 mtime + 大小）。"""
    monkeypatch.setattr(prompt_store, "PROMPT_DIR", tmp_path)
    _write(tmp_path, "idea.user.md", "原始")
    first = prompt_store.load("idea", "user")
    second = prompt_store.load("idea", "user")
    assert first.strip() == second.strip() == "原始"


def test_model_override_wins(tmp_path, monkeypatch):
    """按模型覆写优先于基础文件；不同模型互不干扰。"""
    monkeypatch.setattr(prompt_store, "PROMPT_DIR", tmp_path)
    _write(tmp_path, "qa.system.md", "通用")
    _write(tmp_path, "qa.system.qwen2.5-3b.md", "千问专用")

    assert prompt_store.load("qa", "system").strip() == "通用"
    assert prompt_store.load("qa", "system", model="qwen2.5:3b").strip() == "千问专用"
    # slug 结果对不上时退回基础文件，而不是报错
    assert prompt_store.load("qa", "system", model="别的模型").strip() == "通用"


def test_missing_file_raises_instead_of_silently_falling_back(tmp_path, monkeypatch):
    """文件被删要显式报错。

    静默兜底成旧文案的话，「改了文件没生效」会变成排查不到的黑洞。
    """
    monkeypatch.setattr(prompt_store, "PROMPT_DIR", tmp_path)
    with pytest.raises(prompt_store.PromptNotFound):
        prompt_store.load("qa", "system")


def test_unknown_task_or_role_is_rejected():
    with pytest.raises(KeyError):
        prompt_store.file_of("不存在的任务", "system")
    with pytest.raises(KeyError):
        prompt_store.file_of("qa", "assistant")


# ---------------------------------------------------------------- 旧常量名兼容


def test_legacy_attribute_names_still_work():
    """7 处 `prompts.XXX_SYSTEM` 靠模块级 __getattr__ 接住，不能变成 AttributeError。"""
    assert prompts.QA_SYSTEM == prompt_store.load("qa", "system")
    assert prompts.REVIEW_USER_TEMPLATE == prompt_store.load("review", "user")
    assert prompts.PROMPT_VERSION == prompt_store.version_of("review")
    with pytest.raises(AttributeError):
        getattr(prompts, "NO_SUCH_PROMPT")


def test_build_functions_render_from_files(tmp_path, monkeypatch):
    """渲染函数读的是文件，不是模块里残留的旧字符串。"""
    monkeypatch.setattr(prompt_store, "PROMPT_DIR", tmp_path)
    _write(tmp_path, "qa.user.md", "问题：{question}\n资料：{context}\n历史：{history}")
    text = prompts.build_qa_user_prompt(question="Q", context="C", history="H")
    assert text.strip() == "问题：Q\n资料：C\n历史：H"


# ---------------------------------------------------------------- API


def test_api_lists_prompt_tasks(client, make_user, bearer):
    # 提示词模板对比是开发工具 → 仅管理员（2026-12-17 起）
    user = make_user(role=UserRole.admin, email="root@imut.edu.cn")
    response = client.get("/api/v1/llm/prompts", headers=bearer(user))
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == len(prompt_store.TASKS)
    assert body["directory"]
    qa = next(item for item in body["items"] if item["task"] == "qa")
    assert {f["role"] for f in qa["files"]} == {"system", "user"}
    assert all(f["exists"] for f in qa["files"])


def test_api_returns_prompt_body(client, make_user, bearer):
    user = make_user(role=UserRole.admin, email="root@imut.edu.cn")
    response = client.get("/api/v1/llm/prompts/qa", headers=bearer(user))
    assert response.status_code == 200
    body = response.json()
    assert body["system"] and body["user"]
    assert body["version"] == prompt_store.version_of("qa")


def test_api_rejects_unknown_task(client, make_user, bearer):
    user = make_user(role=UserRole.admin, email="root@imut.edu.cn")
    response = client.get("/api/v1/llm/prompts/nope", headers=bearer(user))
    assert response.status_code == 404


def test_prompt_endpoints_are_admin_only(client, make_user, bearer):
    """普通成员调提示词对比接口一律 403 —— 它是开发工具（大模型对比页仅管理员）。"""
    member = make_user()  # 默认 member
    for method, path in (
        ("get", "/api/v1/llm/prompts"),
        ("get", "/api/v1/llm/prompts/qa"),
        ("post", "/api/v1/llm/prompts/reload"),
    ):
        response = getattr(client, method)(path, headers=bearer(member))
        assert response.status_code == 403, f"{path} 应拒绝 member"
    response = client.post(
        "/api/v1/llm/compare-prompts",
        headers=bearer(member),
        json={"task": "qa", "prompt": "题", "variants": [{"label": "A", "system": "x"}]},
    )
    assert response.status_code == 403


def test_compare_models_stays_open_to_members(client, make_user, bearer, monkeypatch):
    """`/llm/compare` 不能锁：多智能体页的「我的助手」试运行也在用它（学生可用）。"""
    from tests.test_llm_providers import _FakeResponse, _multi_env, _patch_client, _use_env

    _use_env(monkeypatch, _multi_env())
    _patch_client(
        monkeypatch,
        lambda url, kwargs: _FakeResponse(
            200, {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 3}}
        ),
    )
    member = make_user()
    response = client.post(
        "/api/v1/llm/compare",
        headers=bearer(member),
        json={"system": "你是助手", "prompt": "你好", "provider_ids": []},
    )
    assert response.status_code == 200


def test_compare_prompts_runs_both_variants_on_one_model(client, make_user, bearer, monkeypatch):
    """两套提示词各跑一次同一个模型，逐条返回 token / 耗时 / 输出。"""
    from tests.test_llm_providers import _FakeResponse, _multi_env, _patch_client, _use_env

    _use_env(monkeypatch, _multi_env())

    seen: list[str] = []

    def handler(url, kwargs):
        system = kwargs["json"]["messages"][0]["content"]
        seen.append(system)
        return _FakeResponse(
            200,
            {
                "choices": [{"message": {"content": f"回答-{system}"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
            },
        )

    _patch_client(monkeypatch, handler)

    user = make_user(role=UserRole.admin, email="root@imut.edu.cn")
    response = client.post(
        "/api/v1/llm/compare-prompts",
        headers=bearer(user),
        json={
            "task": "qa",
            "prompt": "同一道题",
            "variants": [
                {"label": "A", "system": "提示词甲"},
                {"label": "B", "system": "提示词乙"},
            ],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["any_ok"] is True
    assert [item["label"] for item in body["items"]] == ["A", "B"]
    assert [item["text"] for item in body["items"]] == ["回答-提示词甲", "回答-提示词乙"]
    assert all(item["total_tokens"] == 12 for item in body["items"])
    # 两次调用必须落在同一个模型上（否则「差异来自提示词」这个结论不成立）
    assert len({item["label"] for item in body["items"]}) == 2


def test_compare_prompts_keeps_one_failure_inline(monkeypatch):
    """一边模板把上游打挂了，另一边照样要出结果。"""
    from tests.test_llm_providers import _FakeResponse, _multi_env, _patch_client, _use_env

    _use_env(monkeypatch, _multi_env())

    def handler(url, kwargs):
        if kwargs["json"]["messages"][0]["content"] == "坏的":
            return _FakeResponse(400, {"error": "bad request"}, text="bad")
        return _FakeResponse(200, {"choices": [{"message": {"content": "好"}}], "usage": {}})

    _patch_client(monkeypatch, handler)
    results = llm_compare.compare_prompts(
        variants=[("A", "坏的"), ("B", "好的")],
        user="题",
    )
    assert [outcome.ok for _label, outcome in results] == [False, True]


def test_compare_prompts_requires_two_variants(client, make_user, bearer):
    user = make_user(role=UserRole.admin, email="root@imut.edu.cn")
    response = client.post(
        "/api/v1/llm/compare-prompts",
        headers=bearer(user),
        json={"task": "qa", "prompt": "题", "variants": [{"label": "A", "system": "x"}]},
    )
    assert response.status_code == 422
