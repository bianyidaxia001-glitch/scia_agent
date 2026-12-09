"""本体契约与注册表（B9-2）。

## 解决什么问题

改造前 `graph.py:404` 是这样的：

    if _is_finance_document(document):
        _build_finance_document(...)      # 金融词典 381 条
    else:
        ...材料抽取...                     # 材料词典 302 条

两个问题：
1. **只有两条路** —— 第三学科（教育/医学/计算机/土木）掉进材料分支，
   实测抽出 0 个实体（`docs/B9_抽取基线.md`）；
2. **加学科要改 `graph.py`** —— 每加一个学科都要动这段 if/else，
   而动它就有碰坏已验证路径的风险。

改成「查表 + 兜底」：`registry.for_document(doc)` 返回一个 `OntologySpec`，
`graph.py` 按 `spec.extractor_kind` 分派。加学科 = 注册一个新 spec，不改 `graph.py`。

## 设计上的三条取舍

**① 契约里只放「形状」，不放「怎么抽」。**
`OntologySpec` 描述「有哪些实体类型、哪些谓词、词条多少」，
具体的抽取实现由 `lexicon_extract` 这个回调承载。
这样材料/金融的 adapter 可以是**纯转发**（把现有常量拍平成统一形状），
一行现有逻辑都不复制 —— 复制就会分叉，分叉就会不一致。

**② `extractor_kind` 只有两个值。**
`lexicon`（有词典，确定性）与 `llm`（无词典，靠模型）。
不做「混合」这个第三值 —— 混合是**调用方的策略**（词典优先、模型补漏），
不是本体自己的属性。写进本体里会让「这个本体怎么抽」变得不可预测。

**③ 没有 `subject_tags` 的本体就是兜底。**
`generic` 的 `subject_tags` 是空元组，所以任何标签都匹配不到它 ——
它在 `for_document` 的最后一步被返回。这样「兜底」是个**数据属性**，
不是 `if` 分支，加第二个兜底本体时不用改代码。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

#: 实体类型 id 的长度上限（`graph_entities.entity_type` 是 VARCHAR(24)）。
#: 超了会被 SQLite 静默截断 —— 截断后两个不同类型可能合并成一个，非常难查。
MAX_ENTITY_TYPE_LEN = 24

#: 谓词 id 的长度上限（`graph_relations.predicate` 是 VARCHAR(32)）。
MAX_PREDICATE_LEN = 32


@dataclass(frozen=True)
class EntityTypeSpec:
    """一种实体类型。"""

    id: str
    """存库用的英文标识。必须是 ASCII、小写下划线、≤24 字符。"""

    label: str
    """前端显示的中文名。"""

    description: str = ""
    """定义（给 LLM 与本体评审看）。写清「什么算这一类、什么不算」。"""

    def __post_init__(self) -> None:
        if len(self.id) > MAX_ENTITY_TYPE_LEN:
            raise ValueError(
                f"实体类型 id {self.id!r} 超过 {MAX_ENTITY_TYPE_LEN} 字符 —— "
                f"`graph_entities.entity_type` 是 VARCHAR(24)，超长会被 SQLite 静默截断"
            )


@dataclass(frozen=True)
class PredicateSpec:
    """一种关系谓词。

    `subject_types` / `object_types` 是**约束**：LLM 抽出的关系若不符合，
    调用方应当丢弃。这也是防「任意两两相连」的唯一手段 ——
    没有约束时模型会把句子里所有实体两两连起来，图变成毛球。
    """

    id: str
    label: str
    subject_types: tuple[str, ...]
    object_types: tuple[str, ...]
    description: str = ""

    def __post_init__(self) -> None:
        if len(self.id) > MAX_PREDICATE_LEN:
            raise ValueError(
                f"谓词 id {self.id!r} 超过 {MAX_PREDICATE_LEN} 字符 —— "
                f"`graph_relations.predicate` 是 VARCHAR(32)"
            )

    def allows(self, subject_type: str, object_type: str) -> bool:
        """这条边是否被本谓词允许。

        `("*",)` 表示不限 —— 给素材型谓词留的口子（如材料的 `affects`
        可以连参数→缺陷，也可以连参数→性能）。
        """
        s_ok = "*" in self.subject_types or subject_type in self.subject_types
        o_ok = "*" in self.object_types or object_type in self.object_types
        return s_ok and o_ok


#: 词典抽取的回调签名：文本 → {实体类型 id: [实体名, ...]}。
#: 没有词典的本体传 `None`。
LexiconExtract = Callable[[str], dict[str, list[str]]]


@dataclass(frozen=True)
class OntologySpec:
    """一套学科本体的完整描述。"""

    id: str
    """`additive` / `corporate_finance` / `generic` …… 存库与前端都用它。"""

    name: str
    """中文名，如「增材制造」「公司金融实证」「通用」。"""

    extractor_kind: str
    """`lexicon` 或 `llm`。见模块 docstring 的取舍②。"""

    entity_types: tuple[EntityTypeSpec, ...]
    predicates: tuple[PredicateSpec, ...]

    subject_tags: tuple[str, ...] = ()
    """命中这些学科标签就走本本体。空元组 = 兜底（见取舍③）。"""

    term_count: int = 0
    """词典词条数。0 表示纯 LLM。仅用于展示与「这个本体覆盖多广」的判断。"""

    lexicon_extract: LexiconExtract | None = None
    """词典抽取实现。`extractor_kind == "lexicon"` 时必须有。"""

    notes: str = ""
    """给维护者看的说明（为什么这么分类、已知缺口）。"""

    def __post_init__(self) -> None:
        if self.extractor_kind not in ("lexicon", "llm"):
            raise ValueError(f"extractor_kind 只能是 lexicon / llm，收到 {self.extractor_kind!r}")
        if self.extractor_kind == "lexicon" and self.lexicon_extract is None:
            raise ValueError(f"本体 {self.id!r} 声明为 lexicon，但没给 lexicon_extract")
        ids = [e.id for e in self.entity_types]
        if len(ids) != len(set(ids)):
            raise ValueError(f"本体 {self.id!r} 的实体类型 id 有重复：{ids}")
        pids = [p.id for p in self.predicates]
        if len(pids) != len(set(pids)):
            raise ValueError(f"本体 {self.id!r} 的谓词 id 有重复：{pids}")
        # 谓词引用的类型必须真实存在 —— 写错一个字母会让所有该谓词的边被丢弃，
        # 而且症状是「图上没有这类关系」，很难定位到拼写错误
        known = set(ids)
        for p in self.predicates:
            for t in p.subject_types + p.object_types:
                if t != "*" and t not in known:
                    raise ValueError(
                        f"本体 {self.id!r} 的谓词 {p.id!r} 引用了未定义的类型 {t!r}"
                    )

    @property
    def is_fallback(self) -> bool:
        return not self.subject_tags

    def entity_type_labels(self) -> dict[str, str]:
        return {e.id: e.label for e in self.entity_types}

    def predicate_labels(self) -> dict[str, str]:
        return {p.id: p.label for p in self.predicates}

    def taxonomy(self) -> dict[str, list[str]]:
        """类型 → 该类型可发出的谓词。给 LLM 提示词与前端展示用。"""
        out: dict[str, list[str]] = {e.id: [] for e in self.entity_types}
        for p in self.predicates:
            for t in p.subject_types:
                if t in out:
                    out[t].append(p.id)
        return out


class OntologyRegistry:
    """本体注册表。查表 + 兜底，见模块 docstring。

    ## 两个不同的「兜底」（2026-12-09 接线时发现必须区分）

    | 概念 | 什么时候用 | 用哪个 |
    |---|---|---|
    | **fallback**（`subject_tags` 为空） | 明确知道该文献是「未注册学科」，要被 LLM 抽 | `generic` |
    | **default**（`is_default=True`） | **不知道**它是什么学科（无标签 / 标签是内部标记） | `additive`（保持旧行为） |

    为什么必须分成两个：改造前「无标签 → 材料分支」是既有行为，改成
    「无标签 → generic」会让演示库和 14 个测试一起红（LLM 未配置时抽出 0 个）。
    而「有第三学科标签 → generic」才是 B9 想要的新能力。

    「不知道是什么学科」和「知道它不是已知学科」是两件事，混在一起就只能二选一。
    """

    def __init__(self, specs: Iterable[OntologySpec], *, default_id: str | None = None) -> None:
        self._specs: list[OntologySpec] = list(specs)
        self._by_id: dict[str, OntologySpec] = {}
        for spec in self._specs:
            if spec.id in self._by_id:
                raise ValueError(f"本体 id 重复：{spec.id!r}")
            self._by_id[spec.id] = spec

        fallbacks = [s for s in self._specs if s.is_fallback]
        if len(fallbacks) != 1:
            raise ValueError(
                f"必须有且只有一个兜底本体（subject_tags 为空），当前 {len(fallbacks)} 个："
                f"{[s.id for s in fallbacks]}"
            )
        self._fallback = fallbacks[0]

        if default_id is None:
            # 不指定时取第一个 lexicon 本体 —— 它代表「系统最擅长的那套」，
            # 无标签文献走它最可能抽出东西
            lexicons = [s for s in self._specs if s.extractor_kind == "lexicon"]
            if not lexicons:
                raise ValueError("没有 lexicon 本体，必须显式指定 default_id")
            default_id = lexicons[0].id
        if default_id not in self._by_id:
            raise ValueError(f"default_id {default_id!r} 不在注册表里")
        self._default_id = default_id

    # ------------------------------------------------------------------ 查询

    def all(self) -> list[OntologySpec]:
        return list(self._specs)

    def get(self, spec_id: str) -> OntologySpec:
        try:
            return self._by_id[spec_id]
        except KeyError:
            raise KeyError(f"未注册的本体 {spec_id!r}；已注册：{sorted(self._by_id)}") from None

    def by_kind(self, kind: str) -> list[OntologySpec]:
        return [s for s in self._specs if s.extractor_kind == kind]

    @property
    def fallback(self) -> OntologySpec:
        """未注册学科用的本体（generic）。"""
        return self._fallback

    @property
    def default(self) -> OntologySpec:
        """学科未知时用的本体（additive，保持旧行为）。"""
        return self._by_id[self._default_id]

    # ------------------------------------------------------------------ 分流

    def for_tags(self, tags_text: str | None) -> OntologySpec:
        """按学科标签选本体。**只在命中已知学科时切换，否则一律 default。**

        ## 为什么这里保守到「几乎不切」

        2026-12-09 接线时实测：光靠标签文字区分不了两件事 ——

        | 标签 | 实际含义 |
        |---|---|
        | `\\|demo-seed\\|` / `\\|检索导入\\|` | **内部来源标记**，不是学科 |
        | `\\|临床医学\\|` | **第三学科**，该走 generic |

        两者都不含 lexicon 本体的 `subject_tags`，按「没命中就兜底」的写法
        会被同等对待 —— 于是演示库里的 demo-seed 文献一起掉进 generic，
        测试环境 LLM 未配置，抽出 0 个实体，**12 个既有测试立刻红**。

        所以这一版只做「命中已知学科就切」，其余全部 default（additive）。
        真正的自动分流等 B9-7 的学科判定（按摘要判 + 置信度），
        那一步才能区分「这是医学」和「这是内部标记」。

        generic 现在通过 `for_document(..., ontology_id="generic")` 显式指定 ——
        测试与「用户手动选学科」都走这条路。

        多个本体命中时取**注册顺序靠前**的那个：语料打多标签时，
        先注册的认为是主学科。
        """
        text = (tags_text or "").strip()
        if not text or text.strip("|").strip() == "":
            return self.default

        for spec in self._specs:
            if spec.is_fallback:
                continue
            if any(tag in text for tag in spec.subject_tags):
                return spec

        # 有标签但没有任何 lexicon 本体认领。
        # 无法判断这是「内部标记」还是「第三学科」→ 保守走默认，保持旧行为。
        # B9-7 之后这里会先调学科判定，判出第三学科才返回 fallback。
        return self.default

    def for_subject(self, subject: str | None) -> OntologySpec:
        """按**学科名**选本体（B9-7）。学科名来自 `documents.subject`。

        三档：
        1. 学科名命中某个 lexicon 本体的 `subject_tags` → 用它；
        2. 学科名非空但谁都不认（如「临床医学」「经济学」）→ **fallback（generic）**；
        3. 学科名为空 → **default**。调用方应改用 `for_document()`，它会先查标签。

        与 `for_tags` 的区别：这一层**明确知道**这是个学科名（`subject` 三列由
        `subject_detection` 写入，只有判过才有值），所以「不认」就意味着
        「确认是未注册学科」，可以放心走 generic。

        `for_tags` 做不到这件事 —— 标签里混着 `demo-seed` 这类内部标记，
        「不认」可能只是「这不是学科」。
        """
        name = (subject or "").strip()
        if not name:
            return self.default
        for spec in self._specs:
            if spec.is_fallback:
                continue
            if name in spec.subject_tags:
                return spec
        return self._fallback

    def for_document(self, document, *, ontology_id: str | None = None) -> OntologySpec:
        """选本体。优先级：显式指定 > 已判学科 > 学科标签 > 默认。

        `ontology_id` 显式指定时直接用它（测试、或用户手动选学科）。

        为什么「已判学科」排在「标签」前面：`subject` 三列是三级判定的结果
        （用户声明 > 标签 > LLM），已经比裸标签更可信、还带置信度。
        `document.subject` 有值但来源是 `pending` 时**不采信** —— 那正是
        「判不准」的情况，此时退回标签/默认更安全。
        """
        if ontology_id:
            return self.get(ontology_id)

        subject = getattr(document, "subject", None)
        source = getattr(document, "subject_source", None)
        if subject and source and source != "pending":
            return self.for_subject(subject)

        return self.for_tags(getattr(document, "tags_text", None))
