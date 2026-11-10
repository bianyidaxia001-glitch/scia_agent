"""多轮指代消解（B-2）的用例。

重点验证"三道闸门"：没有历史、没有指代词、模型不可用时，
都不能白花一次模型调用，也不能改变检索用的原问题。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import llm, qa


def _msg(role: str, content: str):
    return SimpleNamespace(role=role, content=content)


HISTORY = [
    _msg("user", "扫描速度对致密度有什么影响？"),
    _msg("assistant", "扫描速度提高会导致熔池体积减小、冷却速率上升，容易出现球化与未熔合缺陷。"),
]


def test_no_history_skips_rewrite():
    """首轮提问无从消解，直接返回原问题。"""
    question, changed = qa._resolve_reference(
        question="它的阈值是多少？", history=None, llm_client=object()
    )
    assert question == "它的阈值是多少？"
    assert changed is False


def test_short_history_skips_rewrite():
    """只有一条消息时也算"无上下文"。"""
    question, changed = qa._resolve_reference(
        question="它的阈值是多少？", history=HISTORY[:1], llm_client=object()
    )
    assert changed is False


def test_self_contained_question_skips_rewrite(monkeypatch):
    """问题里没有指代词时不应调用模型。"""

    def boom(**kwargs):  # 一旦被调到就说明闸门失效
        raise AssertionError("自包含问题不应触发模型调用")

    monkeypatch.setattr(llm, "chat_json", boom)

    question, changed = qa._resolve_reference(
        question="激光熔覆的扫描速度对致密度有什么影响？",
        history=HISTORY,
        llm_client=object(),
    )
    assert changed is False
    assert question.startswith("激光熔覆")


def test_llm_unavailable_degrades_to_original(monkeypatch):
    """模型不可用时静默降级，不能抛错打断作答。"""

    def raise_llm_error(**kwargs):
        raise llm.LLMError("boom", kind="network")

    monkeypatch.setattr(llm, "chat_json", raise_llm_error)

    question, changed = qa._resolve_reference(
        question="它的阈值是多少？", history=HISTORY, llm_client=object()
    )
    assert question == "它的阈值是多少？"
    assert changed is False


def test_reference_question_is_rewritten(monkeypatch):
    """有指代且模型可用时，返回自包含问题且 changed=True。"""

    def fake_chat_json(**kwargs):
        return {"question": "扫描速度超过多少会导致球化缺陷？", "changed": True}, {}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)

    question, changed = qa._resolve_reference(
        question="它超过多少会出现气孔？", history=HISTORY, llm_client=object()
    )
    assert question == "扫描速度超过多少会导致球化缺陷？"
    assert changed is True


def test_rewrite_result_identical_to_original_is_not_counted(monkeypatch):
    """模型原样返回时不算改写，避免上层误判。"""

    def fake_chat_json(**kwargs):
        return {"question": "它的阈值是多少？", "changed": False}, {}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)

    question, changed = qa._resolve_reference(
        question="它的阈值是多少？", history=HISTORY, llm_client=object()
    )
    assert question == "它的阈值是多少？"
    assert changed is False


@pytest.mark.parametrize("bad", ["", "   ", None])
def test_empty_rewrite_falls_back(monkeypatch, bad):
    """模型返回空串时回落到原问题。"""

    def fake_chat_json(**kwargs):
        return {"question": bad, "changed": True}, {}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)

    question, changed = qa._resolve_reference(
        question="它的阈值是多少？", history=HISTORY, llm_client=object()
    )
    assert question == "它的阈值是多少？"
    assert changed is False


@pytest.mark.parametrize(
    "question",
    [
        "其中扫描速度的影响最大",
        "其他文献也有类似结论",
        "尤其是高功率下会怎样",
        "其余样本不足",
        "其次要看冷却速率",
    ],
)
def test_common_qi_phrases_do_not_trigger_rewrite(question: str, monkeypatch):
    """「其中/其他/尤其/其实/其余/其次」不是指代，不得触发模型调用。

    单独一个「其」在中文里极常见，早期实现把它当指代词，
    实测 4/4 误触发，每次白烧一次模型调用（也会拖慢首字）。
    """

    def boom(**kwargs):
        raise AssertionError(f"「{question}」不应触发指代消解")

    monkeypatch.setattr(llm, "chat_json", boom)

    returned, changed = qa._resolve_reference(
        question=question, history=HISTORY, llm_client=object()
    )
    assert changed is False
    assert returned == question


@pytest.mark.parametrize(
    "question", ["它的阈值是多少", "该方法适用于钛合金", "其参数范围是多少"]
)
def test_real_references_still_trigger(question: str, monkeypatch):
    """收紧正则后，真正的指代仍要能被识别。"""

    def fake_chat_json(**kwargs):
        return {"question": "改写结果", "changed": True}, {}

    monkeypatch.setattr(llm, "chat_json", fake_chat_json)

    returned, changed = qa._resolve_reference(
        question=question, history=HISTORY, llm_client=object()
    )
    assert changed is True
    assert returned == "改写结果"
