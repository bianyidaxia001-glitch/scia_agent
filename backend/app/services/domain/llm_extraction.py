"""LLM 通用抽取器（B9-4）：任何学科都能抽出实体与关系。

## 为什么需要它

`generic_ontology` 定了 6 个类型 5 个谓词，但**谁来填**？词典只覆盖增材制造
与公司金融实证两个窄领域（B9-1 实测）。第三学科没有任何词典可用，
只能让模型读原文抽。

## 三道防线（都是「不做就会出事」的）

**① 类型白名单**
模型只能从 6 个类型里选。不在白名单里的直接丢弃 —— 不重试、不映射。
让模型自由发明类型会让 200 篇文献产生 200 套类型名，图谱按类型聚合时散架。

**② `quote` 必须在原文里逐字找到**
这是**防幻觉的唯一硬手段**。模型编一个概念出来时，给不出原文的那一句。
校验用子串匹配（去掉首尾空白后 `in text`），找不到就丢这条。

**③ 温度 0 + 结果落库**
同一篇文献跑两次必须同结果 —— 图谱要当证据用。
温度 0 管住采样随机性；落库管住「历史结果不随模型升级改变」（在调用方做）。

## 为什么单 chunk 失败只跳过

一篇文献切 5 个 chunk，第 3 个模型返回了破损 JSON。有两种选择：
- 整篇失败 → 用户白等一次，前 2 个 chunk 的有效结果也丢了
- 跳过第 3 个 → 得到 80% 的结果

选后者，但要把失败**记进日志与返回值**，不能静默丢。

## 为什么不用 `parse_json_content` 的宽松兜底

`llm.parse_json_content` 会做「从文本里抠出第一个 JSON 对象」这类容错。
对问答场景合适（宁可给出答案），对抽取不合适 —— 抠出来的可能是模型
解释文字里的片段，抽出的实体位置全错。**解析失败就当该 chunk 失败**，
宁可少抽不要脏抽。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from app.services import llm
from app.services.domain.generic_ontology import (
    ENTITY_TYPES,
    GENERIC_ONTOLOGY,
    PREDICATE_LINES,
    TYPE_LINES,
)

logger = logging.getLogger(__name__)

#: 单 chunk 的实体上限。超了多半是模型把整段话拆碎了，宁可截断。
MAX_ENTITIES_PER_CHUNK = 30

#: 单 chunk 的关系上限。n 个实体最坏 n²/2 条边，30 个就是 435 条 —— 那种图没法看。
MAX_RELATIONS_PER_CHUNK = 60

#: `quote` 最短长度。太短的 quote（如「研究」）无法据此回溯，等于没有依据。
MIN_QUOTE_LEN = 4

#: `quote` 最长长度。再长就不是"那一句"了，是整段。
MAX_QUOTE_LEN = 120

_ENTITY_TYPE_IDS = {e.id for e in ENTITY_TYPES}
_PREDICATES = {p.id: p for p in GENERIC_ONTOLOGY.predicates}


class ExtractionError(RuntimeError):
    """该 chunk 抽取失败（JSON 破损、模型未配置等）。调用方决定是否跳过。"""


#: 抽取器自身的代码版本。改了 `parse_extraction` 的清洗规则（类型白名单、
#: quote 校验口径、上限）就要 +1 —— 那会让所有 generic 缓存失效、下次建图重抽。
#:
#: 为什么与提示词版本分开：一个管"文案"，一个管"代码"，改哪个都是人手动决定的。
#: 分开记才能知道「这次重抽是因为改了提示词，还是改了清洗逻辑」。
#: 但缓存失效的条件是**任一变化**，所以对外用 `ontology_version()` 拼起来。
EXTRACTOR_REVISION = "1"


def prompt_version() -> str:
    """提示词版本（`generic-extract.system.md` 的 front-matter）。"""
    from app.services import prompt_store

    return prompt_store.version_of("generic-extract")


def ontology_version() -> str:
    """generic 本体的完整版本串：`提示词版本+代码版本`。

    拼在一起的理由：改文案与改清洗规则都会改变抽取结果，两种情况下缓存都必须失效。
    分成两个字段让调用方容易漏比一个 —— 而漏比的后果是「改了规则但图没变」，
    极难察觉。
    """
    return f"{prompt_version()}+code{EXTRACTOR_REVISION}"


@dataclass
class ExtractedEntity:
    name: str
    type: str
    quote: str


@dataclass
class ExtractedRelation:
    subject: str
    predicate: str
    object: str
    quote: str
    confidence: float


@dataclass
class ChunkExtraction:
    """单 chunk 的抽取结果。"""

    entities: list[ExtractedEntity] = field(default_factory=list)
    relations: list[ExtractedRelation] = field(default_factory=list)

    #: 被丢弃的条目计数（按原因分组）。**必须返回给调用方并记日志** ——
    #: 丢弃率突然变高说明提示词或模型变了，这是最早的信号。
    dropped: dict[str, int] = field(default_factory=dict)

    def drop(self, reason: str) -> None:
        self.dropped[reason] = self.dropped.get(reason, 0) + 1


def _system_prompt() -> str:
    """渲染 system 提示词。

    **不用 `.format()`**：模板里有 JSON 输出示例（大量 `{}`），
    format 会把它们当占位符抛 KeyError。这里只替换两个具名占位符。
    """
    from app.services import prompt_store

    text = prompt_store.load("generic-extract", "system")
    return text.replace("{type_lines}", "\n".join(TYPE_LINES)).replace(
        "{predicate_lines}", "\n".join(PREDICATE_LINES)
    )


def _user_prompt(title: str, chunk: str) -> str:
    from app.services import prompt_store

    return prompt_store.load("generic-extract", "user").format(
        title=title.strip()[:200], chunk=chunk
    )


def _locate_quote(quote: str, text: str) -> str | None:
    """校验 quote 能在原文里逐字找到。返回规范化后的 quote，找不到返回 None。

    三级匹配，由严到宽（都在「同一个 quote」的范围内，不放宽到「同义词」）：

    1. **压缩连续空格后完全相同** —— 模型常把多空格压成一个；
    2. 再去掉首尾标点 —— 模型偶尔漏掉句号；
    3. **去掉所有空白后相同** —— 中文场景必需：数字/英文与汉字之间的空格
       模型加不加都不一定（原文「3847 个」、模型给「3847个」），
       这是排版差异不是内容差异，不该判成幻觉。

    除此之外不做任何「猜」—— 猜同义词就等于给幻觉开后门。
    """
    q = " ".join((quote or "").split())
    if not q or len(q) < MIN_QUOTE_LEN:
        return None
    if len(q) > MAX_QUOTE_LEN:
        q = q[:MAX_QUOTE_LEN]

    haystack = " ".join(text.split())
    if q in haystack:
        return q

    stripped = q.strip("。，、；：！？.,;:!?\"'（）()[]【】")
    if stripped and len(stripped) >= MIN_QUOTE_LEN and stripped in haystack:
        return stripped

    # 第 3 级：去掉所有空白再比。只在前面都不中时才走，避免过早放宽。
    tight_q = "".join(q.split())
    tight_hay = "".join(haystack.split())
    if len(tight_q) >= MIN_QUOTE_LEN and tight_q in tight_hay:
        return stripped or q
    return None


def _as_float(value: Any, default: float = 0.6) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return min(1.0, max(0.0, f))


def parse_extraction(payload: dict[str, Any], text: str) -> ChunkExtraction:
    """把模型返回的 JSON 清洗成结构化结果。

    单独抽成纯函数：不碰网络、不碰数据库，所以能用桩数据覆盖各种脏输入
    （类型越界、quote 找不到、关系指向不存在的实体……）。
    """
    out = ChunkExtraction()

    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list):
        raw_entities = []

    # 名字 → 类型。用于后置校验「关系两端是否都是本 chunk 抽到的实体」。
    seen: dict[str, str] = {}
    for item in raw_entities:
        if len(out.entities) >= MAX_ENTITIES_PER_CHUNK:
            out.drop("实体数超上限")
            break
        if not isinstance(item, dict):
            out.drop("实体不是对象")
            continue
        name = str(item.get("name") or "").strip()
        etype = str(item.get("type") or "").strip()
        quote = item.get("quote")

        if not name or len(name) > 80:
            out.drop("实体名为空或过长")
            continue
        if etype not in _ENTITY_TYPE_IDS:
            # 类型白名单。模型自创类型时丢弃，不重试、不映射。
            out.drop(f"类型越界:{etype[:20]}")
            continue
        located = _locate_quote(str(quote or ""), text)
        if located is None:
            # 防幻觉核心：quote 找不到 = 模型编的，丢弃。
            out.drop("quote 在原文中找不到")
            continue
        if name in seen:
            continue                       # 同名重复，不计数（模型常见的无害重复）
        seen[name] = etype
        out.entities.append(ExtractedEntity(name=name, type=etype, quote=located))

    raw_relations = payload.get("relations")
    if not isinstance(raw_relations, list):
        raw_relations = []

    for item in raw_relations:
        if len(out.relations) >= MAX_RELATIONS_PER_CHUNK:
            out.drop("关系数超上限")
            break
        if not isinstance(item, dict):
            out.drop("关系不是对象")
            continue
        subj = str(item.get("subject") or "").strip()
        pred = str(item.get("predicate") or "").strip()
        obj = str(item.get("object") or "").strip()
        quote = item.get("quote")

        spec = _PREDICATES.get(pred)
        if spec is None:
            out.drop(f"谓词越界:{pred[:20]}")
            continue
        if subj not in seen or obj not in seen:
            # 端点必须是本 chunk 抽到的实体。允许指向别的 chunk 的实体，
            # 会让跨 chunk 拼接出原文没有的关系。
            out.drop("关系端点不在实体表里")
            continue
        if subj == obj:
            out.drop("自环")
            continue
        if not spec.allows(seen[subj], seen[obj]):
            # 谓词的类型约束。没有这一步，模型会把同句所有实体两两连起来。
            out.drop(f"类型不符:{pred}")
            continue
        located = _locate_quote(str(quote or ""), text)
        if located is None:
            out.drop("关系 quote 在原文中找不到")
            continue
        out.relations.append(
            ExtractedRelation(
                subject=subj, predicate=pred, object=obj,
                quote=located, confidence=_as_float(item.get("confidence")),
            )
        )

    return out


def extract_chunk(
    *, title: str, chunk: str, client: Any = None, provider_id: str | None = None
) -> ChunkExtraction:
    """对单个 chunk 调模型抽取。

    `client` 传桩时走桩（测试用），传 None 时用真实 LLM 配置。
    抛 `ExtractionError` 表示这个 chunk 失败，调用方应跳过并记日志。
    """
    if not chunk.strip():
        return ChunkExtraction()

    try:
        payload, model = llm.chat_json(
            system=_system_prompt(),
            user=_user_prompt(title, chunk),
            client=client,
            # 温度 0：抽取要可复现，不是创作
            temperature=0.0,
            max_tokens=3000,
            provider_id=provider_id,
        )
    except llm.LLMError as exc:
        raise ExtractionError(f"模型调用失败：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - 单 chunk 失败不该拖垮整篇
        raise ExtractionError(f"抽取异常：{exc}") from exc

    result = parse_extraction(payload, chunk)
    if result.dropped:
        logger.info(
            "通用抽取丢弃统计 model=%s 实体=%d 关系=%d 丢弃=%s",
            model, len(result.entities), len(result.relations), result.dropped,
        )
    return result
