"""偏好库读进生成提示（B6-6，2026-12-08）。

## 这个文件的重心

**不是**「偏好能不能读出来」——那部分很直白。
重心在两条**默认行为**上：

1. **开关关闭时，生成路径与改造前完全等价**（不查库、不注入）；
2. **偏好是软信号**（提示词里必须写明「不得覆盖文献证据」），
   否则模型会生成「因为您喜欢 X，所以本研究选择 X」这种因果错乱的句子。

第 1 条是 A/B 的前提：两组的差别只应该是「有没有注入偏好」，
不能连「多查了一次库」都算进去。

## 为什么默认关闭

计划表 B6-6 备注原文：「改读取会影响生成结果，要 A/B 对比后再上线」。
"""
from __future__ import annotations

import uuid

import pytest

from app.models.feedback import Preference, PreferenceDimension
from app.services import preference_hint


def _pref(db, user, dimension: str, value: str, positive: int, negative: int):
    """直接构造一条偏好（跳过反馈录入流程，测的是读取侧）。"""
    total = positive + negative
    weight = round((positive - negative) / total, 4) if total else 0.0
    row = Preference(
        user_id=user.id,
        dimension=dimension,
        value=value,
        weight=weight,
        positive_count=positive,
        negative_count=negative,
    )
    db.add(row)
    db.commit()
    return row


@pytest.fixture(autouse=True)
def _clear_preference_flag(monkeypatch):
    """每条用例都从「开关关闭」开始，避免上一条用例的 monkeypatch 泄漏。"""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "RAG_USE_PREFERENCES", False, raising=False)


# ---------------------------------------------------------------------------
# 一、开关默认关闭（A/B 的对照组必须干净）
# ---------------------------------------------------------------------------


def test_disabled_by_default():
    assert preference_hint.is_enabled() is False


def test_disabled_returns_empty_without_querying(db, make_user, monkeypatch):
    """开关关闭时**不查库**。

    ## 为什么要断言「没查库」而不只是「返回空串」

    如果实现是「先查出来、再因为开关关掉而丢掉」，那么：
    - 白读一次库（虽然小，但生成路径本来就慢）；
    - 更糟的是，A/B 的两组会差一次查询 —— 而实验要测的是「注入与否」的影响，
      不是「多查一次」的影响。

    断言方式：把 `select` 打桩，调用时炸掉。
    """
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "增材制造", 5, 0)

    def _boom(*_args, **_kwargs):
        raise AssertionError("开关关闭时不该查偏好库")

    monkeypatch.setattr("app.services.preference_hint.select", _boom, raising=False)

    assert preference_hint.hint_for_generation(db, user=user) == ""


def test_enabled_reads_preferences(db, make_user, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "RAG_USE_PREFERENCES", True, raising=False)

    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "增材制造", 5, 0)

    hint = preference_hint.hint_for_generation(db, user=user)
    assert "增材制造" in hint


# ---------------------------------------------------------------------------
# 二、取了哪些、没取哪些
# ---------------------------------------------------------------------------


def test_collects_positive_and_negative_separately(db, make_user):
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "激光成形", 6, 0)   # +1.0
    _pref(db, user, PreferenceDimension.topic.value, "金融市场", 0, 6)   # -1.0

    result = preference_hint.collect(db, user=user)
    assert any("激光成形" in item for item in result["liked"])
    assert any("金融市场" in item for item in result["disliked"])


def test_weak_signal_is_ignored(db, make_user):
    """正负接近的偏好不注入（`|weight| < 0.3`）。

    ## 为什么这条重要

    `weight = (正-负)/(正+负)`。两正一负 = 0.33，一正一负 = 0。
    权重低说明「用户自己也没想清楚」——把它当偏好注入，
    会让生成结果随一次误点抖动。
    """
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "模棱两可的方向", 1, 1)  # 0.0

    assert preference_hint.collect(db, user=user) == {"liked": [], "disliked": []}


def test_reason_dimension_is_excluded(db, make_user):
    """`reason` 维度不注入。

    ## 为什么

    `reason` 是「为什么不行」（如「证据不足」），那是**质量反馈**。
    拿它去影响选题方向会跑偏 —— 用户嫌证据不足，
    系统却去换研究方向，而问题出在生成时没给够材料。
    """
    user = make_user()
    _pref(db, user, PreferenceDimension.reason.value, "证据不足", 0, 9)

    collected = preference_hint.collect(db, user=user)
    assert collected["disliked"] == []


def test_only_content_dimensions_are_considered(db, make_user):
    """只读 tag / topic / method / venue 四个维度。"""
    assert set(preference_hint.CONTENT_DIMENSIONS) == {
        PreferenceDimension.tag.value,
        PreferenceDimension.topic.value,
        PreferenceDimension.method.value,
        PreferenceDimension.venue.value,
    }


def test_caps_each_side_at_three(db, make_user):
    """正负两侧各最多 3 条 —— 全塞进去会让提示词变长且互相矛盾。"""
    user = make_user()
    for index in range(8):
        _pref(db, user, PreferenceDimension.topic.value, f"喜好{index}", 5 + index, 0)
        _pref(db, user, PreferenceDimension.topic.value, f"厌恶{index}", 0, 5 + index)

    collected = preference_hint.collect(db, user=user)
    assert len(collected["liked"]) == preference_hint.MAX_PER_SIDE
    assert len(collected["disliked"]) == preference_hint.MAX_PER_SIDE


def test_strongest_first(db, make_user):
    """最强的排在前面（正侧降序、负侧按绝对值降序）。"""
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "弱的", 2, 1)    # 0.33
    _pref(db, user, PreferenceDimension.topic.value, "强的", 9, 0)    # 1.0

    liked = preference_hint.collect(db, user=user)["liked"]
    assert "强的" in liked[0]


# ---------------------------------------------------------------------------
# 三、提示词措辞
# ---------------------------------------------------------------------------


def test_hint_has_no_raw_numbers(db, make_user):
    """提示词里不出现权重数值。

    ## 为什么不给数字

    数值是给排序算法用的，不是给语言模型用的。模型拿到「权重 -0.67」
    会倾向于在正文里复述它（「根据您的偏好权重……」），而那是废话。
    模型需要的是**方向**。
    """
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "激光成形", 7, 1)   # 0.75

    hint = preference_hint.build_hint(db, user=user)
    assert "0.75" not in hint
    assert "权重" not in hint
    assert "激光成形" in hint


def test_hint_says_preference_cannot_override_evidence(db, make_user):
    """必须写明「不得覆盖文献证据」。

    ## 不写这句会怎样

    实测（同类任务）模型会把偏好当主要依据，生成出
    「因为您喜欢 X，所以本研究选择 X」这种因果错乱的句子 ——
    而研究的依据应该是文献证据，不是用户的口味。
    """
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "激光成形", 5, 0)

    hint = preference_hint.build_hint(db, user=user)
    assert "不得" in hint
    assert "文献证据" in hint


def test_hint_asks_not_to_repeat_the_preferences(db, make_user):
    """要求模型不要复述偏好设置本身。"""
    user = make_user()
    _pref(db, user, PreferenceDimension.topic.value, "激光成形", 5, 0)

    hint = preference_hint.build_hint(db, user=user)
    assert "不要复述" in hint


def test_empty_preferences_give_empty_string(db, make_user):
    """没有偏好时返回空串（不是 None）—— 调用方只需判 falsy。"""
    user = make_user()
    assert preference_hint.build_hint(db, user=user) == ""


# ---------------------------------------------------------------------------
# 四、健壮性
# ---------------------------------------------------------------------------


def test_read_failure_does_not_break_generation(db, make_user, monkeypatch):
    """读偏好出错时降级为空串，不让生成失败。

    ## 为什么

    偏好是**增强**。因为读偏好出错导致用户生成不出东西，
    代价远大于「这次没考虑偏好」。
    """
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "RAG_USE_PREFERENCES", True, raising=False)

    user = make_user()

    def _boom(*_args, **_kwargs):
        raise RuntimeError("模拟数据库故障")

    monkeypatch.setattr(preference_hint, "build_hint", _boom)

    assert preference_hint.hint_for_generation(db, user=user) == ""


def test_preference_key_is_stable_per_user():
    """A/B 分组键按用户固定 —— 随机分组会让同一个人的体验抖动。"""
    user_id = uuid.uuid4()
    assert preference_hint.preference_key(user_id) == preference_hint.preference_key(user_id)
