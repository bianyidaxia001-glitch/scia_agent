"""文献学科判定（B9-7）。

## 解决什么问题

B9-5 接线时撞到一个天花板：`for_tags()` 只能区分「命中已知学科」与「其余」。
而「其余」里混着两类完全不同的东西：

| 标签 | 实际含义 | 该走哪个本体 |
|---|---|---|
| `\\|demo-seed\\|` / `\\|检索导入\\|` | **内部来源标记**，不是学科 | 默认（保持旧行为） |
| `\\|临床医学\\|` | **第三学科** | generic（LLM 抽取） |

光看标签文字分不出来。所以需要**真的判一次学科**，而不是猜标签。

## 三级判定（顺序有意义）

| 级 | 依据 | 置信度 | 什么时候用 |
|---|---|---|---|
| ① `declared` | 用户建研究方向时指定的学科 | 1.0 | 用户说了算，最高优先 |
| ② `tag` | 文献已有学科标签 | 1.0 | 标签是人工/导入时确定的 |
| ③ `llm` | 模型按标题 + 摘要判 | 模型给的 0–1 | 前两级都没有 |
| — `pending` | 判出来的置信度低于阈值 | — | 标成「待确认」，走默认本体 |

**第 ③ 级低于阈值时不硬判**。宁可显示「学科待确认」，也不要打一个错标 ——
错标的后果是「医学文献被当成增材制造，图谱静默空白」，2026-12-09 之前就是这样。

## 为什么判定是**显式动作**，不进 `build_graph`

`build_graph` 里如果调模型判学科：

- 建一次图要额外 N 次模型调用（199 篇 = 199 次），慢且贵；
- 同一篇文献每次建图可能判出不同学科（LLM 不确定性），图谱会莫名其妙换本体；
- 判定失败会让整次建图失败（学科都没定，没法建）。

所以判定单独跑（脚本 / API），结果**落在 `documents.subject` 三列**上。
`for_document()` 只读这三列，是纯函数、零 IO。

## 候选学科从哪来

候选清单 = 所有已注册本体的 `subject_tags` + **中国研究生学科门类 13 类**。

为什么要带 13 个门类而不是只给「材料科学/金融经济」：模型只能从给定选项里选，
选项里没有「临床医学」时它只能硬凑到「材料科学」——那正是要消灭的错误。
给了门类，它可以说「医学」，我们不认识就走 generic，但至少**名字是对的**。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.document import Document

logger = logging.getLogger(__name__)

#: 判定来源
SOURCE_DECLARED = "declared"
SOURCE_TAG = "tag"
SOURCE_LLM = "llm"
SOURCE_PENDING = "pending"

#: 低于此置信度就标 pending。0.7 的依据：实测 DeepSeek 对明确的医学摘要给 0.9+，
#: 对跨学科/摘要信息不足的给 0.4–0.6，0.7 能把这两档分开。
CONFIDENCE_THRESHOLD = 0.7

#: 中国研究生教育学科门类（13 类，不含军事学 —— 民口高校不招）。
#: 顺序无关，但**不能改字**：模型返回的名字要能在这里精确匹配。
DISCIPLINE_CATEGORIES: tuple[str, ...] = (
    "哲学", "经济学", "法学", "教育学", "文学", "历史学",
    "理学", "工学", "农学", "医学", "管理学", "艺术学", "交叉学科",
)

#: 判定时给模型的补充候选（现有本体的学科词 + 常见细分）。
#: 这层的意义：让模型有机会直接命中已有本体，不必绕道门类。
EXTRA_CANDIDATES: tuple[str, ...] = (
    "材料科学", "增材制造", "金融经济", "计算机科学与技术",
)


def candidates(registry: Any) -> list[str]:
    """候选学科清单 = 已注册本体的 subject_tags + 补充候选 + 13 门类（去重保序）。"""
    out: list[str] = []
    for spec in registry.all():
        for tag in spec.subject_tags:
            if tag not in out:
                out.append(tag)
    for name in EXTRA_CANDIDATES:
        if name not in out:
            out.append(name)
    for name in DISCIPLINE_CATEGORIES:
        if name not in out:
            out.append(name)
    return out


@dataclass
class Detection:
    """一次判定的结果。"""

    subject: str | None
    confidence: float
    source: str
    reason: str = ""

    @property
    def is_confident(self) -> bool:
        return bool(self.subject) and self.confidence >= CONFIDENCE_THRESHOLD

    @property
    def effective_source(self) -> str:
        """落到库里的 `subject_source`：不确定的 LLM 判定降级为 pending。"""
        if self.source == SOURCE_LLM and not self.is_confident:
            return SOURCE_PENDING
        return self.source


def _system_prompt(cands: list[str]) -> str:
    """渲染判定提示词。

    候选清单以**代码**为准注入模板，不在 md 里复制 —— 复制就会分叉
    （改了 `DISCIPLINE_CATEGORIES` 忘了改 md，模型按旧选项答，全被判 pending）。
    """
    from app.services import prompt_store

    text = prompt_store.load("subject-detect", "system")
    return text.replace("{candidates}", "、".join(cands))


def _user_prompt(title: str, abstract: str) -> str:
    from app.services import prompt_store

    return prompt_store.load("subject-detect", "user").format(
        title=(title or "").strip()[:200],
        abstract=(abstract or "").strip()[:1500],
    )


def _normalize_subject(value: str | None, cands: list[str]) -> str | None:
    """把模型返回的学科名对齐到候选清单。

    三种情况：
    - 精确命中 → 用它；
    - 带后缀（「医学（临床）」/「经济学专业」）→ 剥掉后缀再试；
    - 对不上 → 返回 None（**不猜**，猜就等于让模型自创学科名）。
    """
    if not value:
        return None
    name = value.strip()
    if name in cands:
        return name
    for suffix in ("专业", "学科", "门类", "类"):
        if name.endswith(suffix) and name[: -len(suffix)] in cands:
            return name[: -len(suffix)]
    # 含括号的取括号前
    cut = name.split("（")[0].split("(")[0].strip()
    if cut in cands:
        return cut
    return None


def detect_with_llm(
    *, title: str, abstract: str, registry: Any, client: Any = None
) -> Detection:
    """用模型判学科。失败时返回 `pending` 而不是抛异常。

    为什么不抛：判定失败不该让调用方（批量脚本 / API）整体崩。
    一篇判不出就标 pending，下次还能再判。
    """
    from app.services import llm

    cands = candidates(registry)
    if not (title or abstract):
        return Detection(None, 0.0, SOURCE_PENDING, "标题与摘要都为空，无法判定")

    try:
        payload, model = llm.chat_json(
            system=_system_prompt(cands),
            user=_user_prompt(title, abstract),
            client=client,
            # 判定要可复现：同一篇每次建图不该换本体
            temperature=0.0,
            max_tokens=400,
        )
    except Exception as exc:  # noqa: BLE001 - 判定失败降级为 pending
        logger.warning("学科判定调用失败：%s", exc)
        return Detection(None, 0.0, SOURCE_PENDING, f"模型调用失败：{exc}")

    raw_subject = str(payload.get("subject") or "").strip()
    if raw_subject in ("无法判断", "unknown", "未知", "None", ""):
        return Detection(None, 0.0, SOURCE_PENDING, str(payload.get("reason") or "模型判为无法确定"))

    subject = _normalize_subject(raw_subject, cands)
    if subject is None:
        # 模型自创了候选外的名字。不硬塞到最接近的 —— 那会把两类混在一起且无声。
        logger.info("学科判定返回候选外的名字 %r，按 pending 处理", raw_subject)
        return Detection(
            None, 0.0, SOURCE_PENDING,
            f"模型给了候选外的学科「{raw_subject}」，需人工确认",
        )

    try:
        confidence = float(payload.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = min(1.0, max(0.0, confidence))

    return Detection(
        subject=subject,
        confidence=confidence,
        source=SOURCE_LLM,
        reason=str(payload.get("reason") or "")[:200],
    )


def detect_for_document(
    document: Document, *, registry: Any, declared: str | None = None, client: Any = None
) -> Detection:
    """三级判定（不落库）。返回该用哪个学科、什么来源、多少置信度。

    `declared` 是用户声明的学科（来自研究方向 / 手工指定）。传了就以它为准。
    """
    if declared:
        return Detection(declared.strip()[:32], 1.0, SOURCE_DECLARED, "用户指定")

    # 第 ② 级：已有学科标签。
    #
    # 白名单 = 已注册本体的 subject_tags **+ 13 个学科门类**。
    #
    # 为什么门类也要算：2026-12-09 实测，导入时就标了 `tags=["医学"]` 的 3 篇文献
    # 走了第③级、白花 3 次模型调用 —— 因为白名单里只有 lexicon 本体的学科词，
    # 「医学」不在其中，于是被当成「不认识的标签」。
    #
    # 顺序仍是「先具体学科、后门类」：一篇标了 `金融经济` 的文献应该走
    # corporate_finance 而不是停在宽泛的 `经济学`。
    #
    # `demo-seed` / `检索导入` 这类内部标记仍不会命中 —— 它们既不是本体的
    # subject_tags，也不是学科门类，这正是要区分的两件事。
    tags = set(document.tags or [])
    for spec in registry.all():
        for tag in spec.subject_tags:
            if tag in tags:
                return Detection(tag, 1.0, SOURCE_TAG, "命中已有学科标签")
    for category in DISCIPLINE_CATEGORIES:
        if category in tags:
            return Detection(category, 1.0, SOURCE_TAG, "命中学科门类标签")

    # 第 ③ 级：模型判
    title = document.title or ""
    abstract = document.abstract or ""
    return detect_with_llm(title=title, abstract=abstract, registry=registry, client=client)


def apply_detection(db: Session, document: Document, detection: Detection) -> None:
    """把判定结果写进 `documents` 的三列。不 commit（由调用方决定）。"""
    document.subject = detection.subject
    document.subject_confidence = round(detection.confidence, 3)
    document.subject_source = detection.effective_source


def resolve(
    db: Session,
    document: Document,
    *,
    registry: Any,
    declared: str | None = None,
    client: Any = None,
    force: bool = False,
) -> Detection:
    """判定并落库。已有可信判定时直接复用（除非 `force=True`）。

    `force` 的场景：用户改了研究方向、或换了模型想重判。
    """
    if not force and document.subject_source in (
        SOURCE_DECLARED, SOURCE_TAG, SOURCE_LLM
    ) and document.subject:
        return Detection(
            document.subject,
            document.subject_confidence or 0.0,
            document.subject_source,
            "已有判定，跳过",
        )

    detection = detect_for_document(
        document, registry=registry, declared=declared, client=client
    )
    apply_detection(db, document, detection)
    return detection


def subject_stats(db: Session) -> dict[str, Any]:
    """学科判定概况，给前端「待确认 N 篇」提示用。"""
    from sqlalchemy import func, select

    rows = db.execute(
        select(Document.subject, Document.subject_source, func.count())
        .group_by(Document.subject, Document.subject_source)
    ).all()
    by_subject: dict[str, int] = {}
    by_source: dict[str, int] = {}
    pending = 0
    for subject, source, n in rows:
        by_subject[subject or "(未判)"] = by_subject.get(subject or "(未判)", 0) + n
        by_source[source or "(未判)"] = by_source.get(source or "(未判)", 0) + n
        if source == SOURCE_PENDING:
            pending += n
    return {
        "by_subject": by_subject,
        "by_source": by_source,
        "pending": pending,
    }
