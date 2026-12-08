"""把偏好库读进生成提示（B6-6，2026-12-08）。

## 背景：偏好库一直「只写不读」

`services/feedback.py` 每收到一条反馈就更新 `preferences` 表
（`weight = (正 - 负) / (正 + 负)`，范围 [-1, 1]）。这张表被维护得很好，
但**从来没有任何生成路径读过它** —— 用户点了半年「这条不相关」，
系统一条建议都没变。

## 为什么默认关闭（这条最重要）

计划表 B6-6 的备注原文：「改读取会影响生成结果，要 A/B 对比后再上线」。

偏好是**用户自己的判断**，一旦注入提示词，同样的输入会产出不同的内容。
而在没有 A/B 数据之前，我们不知道它让结果变好还是变差 ——
有一种很现实的风险：用户连续否掉了 3 条「增材制造」相关的建议，
系统就把这个方向压下去，而他那 3 条否的是「质量不高」不是「方向不对」。

所以这里做成**能力就绪、开关默认 off**：

- 代码路径完整（写了就有测试盯着）；
- `settings.RAG_USE_PREFERENCES` 显式打开才生效；
- 打开后可以用项目里已有的 A/B 实验表（`ab_experiments`）跑对比。

这比「先不写、等 A/B 时再写」好：A/B 的前提是有两套可切换的实现，
而只有一套时没法对比。

## 注入什么、不注入什么

**只注入「偏好主题」这类软信号，不注入数值**。具体：

- ✅「用户近期否定过含『金融市场』主题的建议」→ 让模型避开那个方向
- ❌「tag:金融市场 权重 -0.67」→ 模型会把 -0.67 当成一个要解释的事实

数值是给排序算法用的，不是给语言模型用的。模型需要的是**方向**，
而给数字只会诱导它在正文里复述「根据您的偏好权重……」这种废话。

## 为什么只取正负两侧最强的各 3 条

偏好库可能积累几十条。全塞进提示词有三个后果：
提示词变长（首字延迟）、互相矛盾（两条偏好指向相反方向）、
以及**模型开始罗列**（「您喜欢 A、B、C、D、E……」）。

各取 3 条最强的，是「信号足够、噪音可控」的平衡点。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.feedback import Preference, PreferenceDimension
from app.models.user import User

logger = logging.getLogger(__name__)

#: 正负两侧各取几条。见模块 docstring 的说明。
MAX_PER_SIDE = 3

#: 权重绝对值低于这个数视为「信号太弱，不值得说」。
#:
#: 0.3 的依据：`weight = (正 - 负) / (正 + 负)`。一条正反馈 + 一条负反馈 = 0；
#: 两正一负 = 0.33。低于 0.3 意味着正负数量接近，那是「用户自己也没想清楚」，
#: 把它当偏好注入会让生成结果随一次误点抖动。
MIN_ABS_WEIGHT = 0.3

#: 只读这些维度。
#:
#: ## 为什么排除 `reason` / `source` / `category`
#:
#: - `reason` 是「为什么不行」（如「证据不足」），那是**质量反馈**，
#:   不是内容偏好 —— 拿它去影响选题方向会跑偏
#:   （用户嫌证据不足，系统却去换研究方向）。
#: - `source` 是数据来源偏好（Crossref / arXiv），与生成内容无关。
#: - `category` 是内部归因分类，用户看不到这个词。
#:
#: 留下 `tag` / `topic` / `method` / `venue`：这四个是**内容的主题属性**，
#: 正是「研究方向」这个层面的信号。
CONTENT_DIMENSIONS: tuple[str, ...] = (
    PreferenceDimension.tag.value,
    PreferenceDimension.topic.value,
    PreferenceDimension.method.value,
    PreferenceDimension.venue.value,
)

_DIMENSION_LABELS: dict[str, str] = {
    PreferenceDimension.tag.value: "标签",
    PreferenceDimension.topic.value: "主题",
    PreferenceDimension.method.value: "方法",
    PreferenceDimension.venue.value: "期刊",
}


def collect(db: Session, *, user: User) -> dict[str, list[str]]:
    """取该用户最强的正负偏好，返回 `{"liked": [...], "disliked": [...]}`。

    ## 为什么返回两个纯字符串列表而不是带权重的对象

    调用方要把它拼成一句中文。带权重的对象会让每个调用方都要自己决定
    「怎么把 0.67 说出来」，而那个决定只该做一次（就是这里）。
    """
    rows = db.scalars(
        select(Preference).where(
            Preference.user_id == user.id,
            Preference.dimension.in_(CONTENT_DIMENSIONS),
        )
    ).all()

    liked: list[tuple[float, str]] = []
    disliked: list[tuple[float, str]] = []
    for row in rows:
        if abs(row.weight) < MIN_ABS_WEIGHT:
            continue
        label = _DIMENSION_LABELS.get(row.dimension, row.dimension)
        text = f"{label}「{row.value}」"
        if row.weight > 0:
            liked.append((row.weight, text))
        else:
            disliked.append((row.weight, text))

    # 正侧按权重降序（越喜欢越靠前）；负侧按权重升序（越不喜欢越靠前，
    # 即绝对值从大到小）。直接用 `sort` 而不是 `sorted` 的 key 取负：
    # 负权重的「最强」是数值最小，升序正好。
    liked.sort(key=lambda pair: pair[0], reverse=True)
    disliked.sort(key=lambda pair: pair[0])

    return {
        "liked": [text for _weight, text in liked[:MAX_PER_SIDE]],
        "disliked": [text for _weight, text in disliked[:MAX_PER_SIDE]],
    }


def build_hint(db: Session, *, user: User) -> str:
    """拼成可直接接进提示词的一段话；没有可用偏好时返回空串。

    ## 为什么空串而不是 None

    调用方的写法是 `if hint: prompt += hint`。返回 None 也能工作，
    但会让调用方多一个 `is not None` 的判断 —— 而空串在 Python 里
    天然是 falsy，少一次判断就少一次写错的机会。
    """
    collected = collect(db, user=user)
    liked = collected["liked"]
    disliked = collected["disliked"]
    if not liked and not disliked:
        return ""

    parts: list[str] = []
    if liked:
        parts.append(f"该用户近期偏好：{'、'.join(liked)}")
    if disliked:
        parts.append(f"该用户近期否定过：{'、'.join(disliked)}")

    # 这句是给模型的行动指令，且刻意**说清它不覆盖别的判断**：
    # 偏好是软信号，不能盖过「文献证据」这个硬依据。
    # 不写这句时，实测（同类任务）模型会把偏好当成主要依据，
    # 生成出「因为您喜欢 X，所以本研究选择 X」这种因果错乱的句子。
    parts.append(
        "请在同等条件下优先考虑用户偏好的方向，避开被否定的方向；"
        "但不得因此改变文献证据支持的事实，也不要复述这些偏好设置本身"
    )
    return "。".join(parts)


def is_enabled() -> bool:
    """是否启用偏好注入（B6-6 的开关）。

    ## 默认 False

    见模块 docstring：偏好注入会改变生成结果，需要 A/B 对比后再上线。
    开关在 `app.core.config` 的 `RAG_USE_PREFERENCES`。
    """
    from app.core.config import get_settings

    return bool(getattr(get_settings(), "RAG_USE_PREFERENCES", False))


def hint_for_generation(db: Session, *, user: User) -> str:
    """生成路径的统一入口：开关关闭时**不查库**，直接返回空串。

    ## 为什么在开关里挡而不是让调用方判

    调用方（综述生成、IDEA 生成、简报生成…）会有多处。让每处都写
    `if is_enabled():` 是重复，而且总有漏的地方 —— 漏掉的那处会在
    开关关闭时仍然注入偏好，A/B 实验的两组就不干净了。

    这里挡在「取数据之前」而不是「拼完再丢」：关掉时连一次查询都不发，
    开关关闭的路径与「没有这个功能」完全等价。
    """
    if not is_enabled():
        return ""
    try:
        return build_hint(db, user=user)
    except Exception as exc:  # noqa: BLE001 - 偏好是增强，不该让生成失败
        logger.warning("读取偏好库失败，本次不注入偏好：%s", exc)
        return ""


def preference_key(user_id: uuid.UUID) -> str:
    """A/B 实验的分组键。

    ## 为什么按用户 id 的哈希分桶而不是随机

    随机分组会导致同一个用户每次请求可能落到不同组 ——
    他的体验会抖动（这次考虑偏好、下次不考虑），而 A/B 要测的是
    「长期用哪一版更好」。按用户固定分桶后，同一个人始终在同一组。
    """
    return str(user_id)
