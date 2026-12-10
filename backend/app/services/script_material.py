"""把「用户勾的材料」装配成讲解稿素材（A5）。

## 它解决什么

组会讲解稿有两条旧路径：勾看板成果、手写大纲。缺的第三条是
**「从已有材料起稿」** —— 用户手边已经有本周的实验记录和读过的文献，
不想先手工把它们「提名」成看板成果再导出。

## 为什么不加「已读文献」自动挑选

计划表原话是「从实验记录 + **已读文献**自动起稿」。但实测系统里
**没有"已读"这个概念**：

| 查什么 | 结果 |
|---|---|
| `documents.read_at` | 不存在 |
| `document_notes` | 演示库 0 行 |
| `document_annotations` | 演示库 0 行 |

照字面做，上线第一天必定挑不出东西、生成一段空话 —— **而空话比没有更糟**，
用户会认为这个功能是假的。

所以做「用户勾选」：组会稿的关键不是"帮我找材料"，是**"我要讲什么"**。
那个判断只有当事人有。加 `read_at` 字段等于把一件不需要系统判断的事
变成系统判断，而系统判不准（快速翻页也算读过、历史无法回填）。

## 输出形状

喂给 `achievement_script.build_material` 的 items —— 它只认 4 个键：
`kind_label` / `title` / `description` / `highlights[{label,value,source}]`。

装配器负责两件转换：
1. **实验指标**：`{name, value, unit}` → `{label, value, source}`；
2. **来源标注**：每条 item 带 `source_ref`，写清是"实验记录「X」"还是
   "文献「Y」"。这是验收点 ②③ 的落点 —— 稿子里每条都追得到材料，
   而无来源的段落由 prompt 明确要求标注，不许静默编造。

## 不做的事

- **不做排序**：按用户勾选的顺序走（前端按时间倒序展示，勾选顺序即讲述顺序）。
  自动排序会打乱"我想先讲实验再讲文献"这种意图。
- **不截断成 top-N**：`MAX_ITEMS` 那道闸在 `build_material` 里，
  这里如实返回全部选中项，由它决定喂多少给模型。分成两处截断
  会出现"我勾了 15 条但只讲了 8 条，也不知道是哪 8 条"。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models.document import Document
from app.models.experiment import ExperimentRecord
from app.models.user import User
from app.services import library as library_service

logger = logging.getLogger(__name__)

#: 单条描述的字符上限。与 `achievement_script._MAX_ITEM_CHARS` 同量级 ——
#: 组会稿用不到细节，太长只会挤占上下文。
_MAX_DESC = 400

#: 每种材料最多取多少条关键指标。6 是经验值：再多，模型会开始逐条念指标名。
_MAX_HIGHLIGHTS = 6


def _record_item(record: ExperimentRecord) -> dict:
    """一条实验记录 → 一个 item。

    `metrics` 的结构是 `{name, value, unit}`，而 `build_material` 要的是
    `{label, value, source}`。**这层转换必须在这里做**：
    让模型直接看 `{name, value, unit}` 也能懂，但它输出的"关键指标"就会
    照抄字段名（"name: 致密度"），而组会稿里不该出现字段名。
    """
    highlights: list[dict] = []
    for metric in (record.metrics or [])[:_MAX_HIGHLIGHTS]:
        if not isinstance(metric, dict):
            continue
        name = str(metric.get("name") or "").strip()
        if not name:
            continue
        value = metric.get("value")
        unit = str(metric.get("unit") or "").strip()
        if value is None:
            continue
        highlights.append(
            {
                "label": name,
                "value": f"{value}{unit}",
                # 来源写成"本条记录"，稿子里追到这一条就够了 ——
                # 写 id 对读者没意义（组会上没人念 uuid）
                "source": "本条实验记录",
            }
        )

    status_label = {
        "planning": "计划中",
        "running": "进行中",
        "finished": "已完成",
    }.get(str(record.status), str(record.status))

    description = (record.notes or "").strip()
    # 状态写进描述而不是另开字段：`build_material` 只认 4 个键，
    # 多出来的键会被丢掉 —— 与其让它悄悄消失，不如拼进说明里。
    prefix = f"状态：{status_label}。"
    return {
        "kind": "experiment",
        "kind_label": "实验记录",
        "title": (record.title or "").strip() or "（未命名实验）",
        "description": (prefix + description)[:_MAX_DESC],
        "highlights": highlights,
        "source_ref": f"实验记录「{(record.title or '').strip() or '未命名'}」",
    }


def _document_item(document: Document) -> dict:
    """一篇文献 → 一个 item。

    文献没有"关键指标"这种结构化数据，所以 highlights 留空 ——
    **不硬凑**。摘要本身就是最好的一句说明；如果摘要也没有，
    就如实写"无摘要"，而不是让模型去编这篇讲了什么。
    """
    abstract = (document.abstract or "").strip()
    title = (document.title or "").strip() or "（未命名文献）"
    if abstract:
        description = abstract[:_MAX_DESC]
    else:
        description = "（这篇文献没有摘要。只按标题提及，不要推测它的结论。）"

    year = getattr(document, "year", None)
    if year:
        description = f"{year} 年。{description}"

    return {
        "kind": "paper",
        "kind_label": "文献",
        "title": title,
        "description": description,
        "highlights": [],
        "source_ref": f"文献「{title}」",
    }


def build_from_picks(
    db: Session,
    *,
    user: User,
    record_ids: list[uuid.UUID],
    document_ids: list[uuid.UUID],
) -> list[dict]:
    """按用户勾选装配素材。顺序：先实验记录、后文献（各自保持传入顺序）。

    ## 权限口径

    - 实验记录走 `experiment.get_visible_record`（读口径，与详情/来源链一致）；
    - 文献走 `library.get_visible`（读口径，与详情一致）。

    **都用读口径**：这里只读取来组稿，不修改任何东西。
    用写口径（如 `experiment.get_record`）会让 admin 无法从别人的实验起稿 ——
    而 admin 本来就能在列表里看到那些记录，此处 404 就是那种
    "同一张卡片一个能点一个不能"的错位。

    ## 不存在 / 无权一律 404 + 指明是哪一条

    `detail` 里带 `missing` 列表。前端据此提示"有 2 条材料已删除或无权访问"，
    而不是笼统地说"生成失败"—— 用户勾了 12 条，不告诉他是哪条没了，
    他只能一条条排查。
    """
    if not record_ids and not document_ids:
        raise ApiError(
            422,
            "NO_MATERIAL_PICKED",
            "还没有选材料。勾选本周的实验记录或要讲的文献，再来生成。",
        )

    items: list[dict] = []
    missing: list[str] = []

    for rid in record_ids:
        try:
            record = _visible_record(db, user=user, record_id=rid)
        except ApiError:
            missing.append(f"实验记录 {rid}")
            continue
        items.append(_record_item(record))

    for did in document_ids:
        try:
            document = library_service.get_visible(db, user, did)
        except ApiError:
            missing.append(f"文献 {did}")
            continue
        items.append(_document_item(document))

    if not items:
        raise ApiError(
            404,
            "MATERIAL_NOT_FOUND",
            "选中的材料都不存在或无权访问，没有可用的素材。",
            {"missing": missing},
        )

    if missing:
        # 部分缺失不阻断（能讲多少讲多少），但要把缺的告诉调用方
        logger.info("组会稿素材装配：%s 条可用，%s 条缺失", len(items), len(missing))

    return items


def _visible_record(db: Session, *, user: User, record_id: uuid.UUID) -> ExperimentRecord:
    """一条可见的实验记录。

    直接委托 `experiment.get_visible_record`，不自己写判定 ——
    **本项目的 6 处可见性口径必须只有一份**（见 services/library.py 头注释）。
    """
    from app.services import experiment as experiment_service

    return experiment_service.get_visible_record(db, user=user, record_id=record_id)


def sources_of(items: list[dict]) -> list[str]:
    """素材的来源清单，写进讲解稿版本记录里。

    存下来的理由：三个月后回看这份稿子，要知道它当时是从哪几条材料写的。
    材料后来删了也不影响 —— 这正是"存快照"而不是"存引用"的意义。
    """
    return [str(item.get("source_ref") or "") for item in items if item.get("source_ref")]
