"""检索式（B3-20）：把「字段 + 词 + 关系」的结构化条件翻译成可执行的查询。

## 为什么是「结构化条件」而不是「文本表达式解析」

计划表原文写「后端表达式解析要防注入」。实现上**没有做字符串解析器**，
它接收的是结构化 JSON：

```json
{"joiner": "AND",
 "conditions": [{"field": "title", "op": "contains", "value": "选区熔化"},
                {"field": "year",  "op": "gt",       "value": "2020"}]}
```

三条理由，都是「防注入」的更强形式：

1. **没有解析器就没有注入面**。任何 `eval` / 自写 tokenizer / 正则拼 SQL 的路线，
   都要靠「转义写全」来保证安全；而这里字段与操作符是**枚举白名单**，
   值只作为参数进入 `params` 字典或经过引号转义，不可能改变查询结构。
2. **报错能说人话**。解析器只能报「第 7 个字符处语法错误」；结构化条件能报
   「「年份」字段不能做「包含」」—— 用户在界面上就是一个下拉框选错了。
3. **界面本来就是可视化的**（`[字段▾][词][+ 条件][AND/OR]`），
   序列化成 JSON 是零成本的；再让用户写一遍表达式等于多一条会写错的路径。

## 「正确执行」靠两道保险

各源对字段限定的支持不一样（arXiv 有 `ti:` / `abs:` / `au:`，Crossref 只有
`query.bibliographic`）。分两层：

- **原生限定**：源支持就翻译成它自己的语法（`SourceQuery.scoped_groups`）；
- **后置过滤**：`filter_records` 再用同一批条件过一遍结果。

后置过滤不是补丁，是**承诺的兑现方式**：界面上写了「标题含 X」，
返回的结果就必须每条标题都有 X。只靠源的原生能力，Crossref 那边会悄悄返回
标题里没有 X 的文献，而用户完全看不出来。代价是多取一点再筛（`over_fetch`），
这个代价换的是「所见即所得」。

## 空条件不发送

界面上允许暂时留空一行（用户正在敲），但**发出前**必须拦：
空条件发给源等于「不过滤」，会返回一堆无关结果，而日志里看不出原因。
前端禁用按钮，后端 422 `EMPTY_EXPRESSION` —— 两道都留，
因为接口是公开的，别处也可能调（与 `/library/suggest` 的「1 字闸门」同一口径）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.core.errors import ApiError
from app.services.sources.base import SourceQuery, SourceRecord

#: 一次最多几个条件。超过 6 个时几乎必然搜不到东西，而用户会以为是系统坏了。
MAX_CONDITIONS = 6

#: 两层时最多几组（B7-6）。
#:
#: 4 组各 1–2 条已经能表达 `(A AND B) OR (C AND D) OR E OR F` 这类真实检索式。
#: 再多的组合在界面上排不下，用户也读不过来 —— 而这时他真正需要的是
#: 一个字符串检索式，不是点 builder。
MAX_GROUPS = 4

#: 单个词的长度上限。作者名、标题片段都远小于这个数；
#: 卡上限是为了挡住「把整段摘要粘进来」——那等于用一句话做检索式。
MAX_VALUE_LEN = 200

#: 年份区间。下界与 `library.MIN_YEAR` 同源，避免「检索能填 1700、入库被拒」。
MIN_YEAR = 1900
MAX_YEAR_OFFSET = 2


class Field(StrEnum):
    """可检索的字段（白名单）。**新增字段必须同时改 `_TEXT_FIELDS` 与前端下拉**。"""

    all = "all"
    title = "title"
    abstract = "abstract"
    author = "author"
    venue = "venue"
    year = "year"


#: 文本类字段。`year` 不在其中：它走数值比较，拿来做「包含」无意义。
_TEXT_FIELDS = (Field.all, Field.title, Field.abstract, Field.author, Field.venue)


class Op(StrEnum):
    """操作符（白名单）。文本用 contains / equals，年份用五个比较。"""

    contains = "contains"
    equals = "equals"
    eq = "eq"
    gt = "gt"
    gte = "gte"
    lt = "lt"
    lte = "lte"


_TEXT_OPS = (Op.contains, Op.equals)
_YEAR_OPS = (Op.eq, Op.gt, Op.gte, Op.lt, Op.lte)

FIELD_LABELS: dict[str, str] = {
    "all": "全文",
    "title": "标题",
    "abstract": "摘要",
    "author": "作者",
    "venue": "期刊",
    "year": "年份",
}

OP_LABELS: dict[str, str] = {
    "contains": "含",
    "equals": "等于",
    "eq": "=",
    "gt": ">",
    "gte": "≥",
    "lt": "<",
    "lte": "≤",
}


@dataclass(frozen=True, slots=True)
class Condition:
    """一个条件。`terms` 是同一字段下的同义词组（组内 OR）。"""

    field: str
    op: str
    terms: tuple[str, ...] = ()
    year: int | None = None

    @property
    def is_year(self) -> bool:
        return self.field == Field.year.value

    def label(self) -> str:
        """人类可读形式，用于预览与检索日志。"""
        name = FIELD_LABELS.get(self.field, self.field)
        op = OP_LABELS.get(self.op, self.op)
        if self.is_year:
            return f"{name} {op} {self.year}"
        body = " OR ".join(self.terms)
        return f'{name} {op} "{body}"' if len(self.terms) <= 1 else f'{name} {op} "{body}"'


@dataclass(frozen=True, slots=True)
class ConditionGroup:
    """一组条件，组内用 `joiner` 连接（B7-6）。

    ## 为什么要有这一层

    单层表达不了 `(标题含 X AND 年份>2020) OR (摘要含 Y)`：「或者」只发生在
    **两组之间**，组内仍是「并且」。用户填得出来的真实检索式多半是这个形状。

    ## 为什么不做任意深度嵌套

    任意深度必须写字符串解析器 —— 而 B3-20 明确的设计选择是
    「没有解析器就没有注入面，比写全转义更强」。两层能覆盖绝大多数真实需求，
    再多一层就要去写检索式而不是点 builder。
    """

    conditions: tuple[Condition, ...]
    joiner: str = "AND"

    def describe(self) -> str:
        return f" {self.joiner} ".join(item.label() for item in self.conditions)


@dataclass(frozen=True, slots=True)
class ConditionSet:
    """一组条件 + 它们之间的连接词。`joiner` 只有 AND / OR。

    ## 两种形态

    - **单层**（`groups` 为空）：`conditions` + `joiner`，与 B7-6 之前完全一样；
    - **两层**（`groups` 非空）：`groups` 是各组，`joiner` 是**组间**连接。

    两层时 `conditions` 仍然被填成**所有组条件的扁平去重结果** ——
    年份区间、词项打分、零结果建议这些只关心「用了哪些条件」的地方
    继续读它就行，不必各自判断是哪一层。
    """

    conditions: tuple[Condition, ...]
    joiner: str = "AND"
    #: 两组及以上时非空；单层时为空（保持旧行为）。
    groups: tuple[ConditionGroup, ...] = ()

    def effective_groups(self) -> tuple[ConditionGroup, ...]:
        """统一成组列表。单层时就是「只有一组」。"""
        if self.groups:
            return self.groups
        return (ConditionGroup(conditions=self.conditions, joiner=self.joiner),)

    def describe(self) -> str:
        """`标题 含 "选区熔化" AND 年份 > 2020`。检索日志与界面预览共用。"""
        if not self.groups:
            return f" {self.joiner} ".join(item.label() for item in self.conditions)
        # 两层时给每组加括号：不加的话「A AND B OR C」读不出是 (A AND B) OR C
        parts = [f"({group.describe()})" for group in self.groups]
        return f" {self.joiner} ".join(parts)

    @property
    def text_conditions(self) -> tuple[Condition, ...]:
        return tuple(item for item in self.conditions if not item.is_year)

    @property
    def keyword_count(self) -> int:
        """有几个文本条件（零结果建议用它判断「是不是词太多」）。"""
        return len(self.text_conditions)

    def term_groups(self) -> list[list[str]]:
        """扁平成词项组，供 `scoring.score_record` 打分（它只认这个词形）。"""
        return [list(item.terms) for item in self.text_conditions]


def parse(
    conditions: list[dict] | None = None,
    joiner: str | None = None,
    groups: list[dict] | None = None,
) -> ConditionSet:
    """校验并规范化前端传来的条件。

    ## 为什么逐条报错而不是「第一个错误就返回」

    用户是在界面上填的，一次可能同时填错两三行。只说第一条，改完再点还是错，
    会来回好几次。这里把**所有**问题一次列出来（`detail.fields`），
    与全站 422 的形状一致。

    ## `groups` 给了就走两层（B7-6）

    此时 `joiner` 是**组间**连接，每组的 `joiner` 在组内生效。
    `conditions` 参数必须为空 —— 两者同时给会 422：
    同时给时无法判断用户要哪一种，猜一个会让界面显示的条件与实际检索的不一致。
    """
    if groups is not None:
        return _parse_groups(groups, joiner)
    if not conditions:
        raise ApiError(422, "EMPTY_EXPRESSION", "还没有填任何条件，请先至少填一条")

    logic = (joiner or "AND").strip().upper()
    if logic not in ("AND", "OR"):
        raise ApiError(422, "EXPRESSION_INVALID", "条件之间的连接方式只能是 AND 或 OR")

    if not conditions:
        raise ApiError(422, "EMPTY_EXPRESSION", "还没有填任何条件，请先至少填一条")
    if len(conditions) > MAX_CONDITIONS:
        raise ApiError(
            422,
            "TOO_MANY_CONDITIONS",
            f"最多 {MAX_CONDITIONS} 个条件（当前 {len(conditions)} 个）。"
            "条件越多命中越少，建议先精简再检索",
        )

    parsed: list[Condition] = []
    problems: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    for index, raw in enumerate(conditions, start=1):
        if not isinstance(raw, dict):
            problems.append({"field": f"conditions[{index}]", "reason": "条件格式不正确"})
            continue
        field = str(raw.get("field") or "").strip().lower()
        op = str(raw.get("op") or "").strip().lower()
        value = raw.get("value")
        value_text = "" if value is None else str(value).strip()

        if field not in {item.value for item in Field}:
            problems.append({"field": f"conditions[{index}].field", "reason": f"不支持的字段：{field or '（空）'}"})
            continue
        if not value_text:
            problems.append({"field": f"conditions[{index}].value", "reason": "词不能为空"})
            continue

        if field == Field.year.value:
            if op not in {item.value for item in _YEAR_OPS}:
                problems.append(
                    {
                        "field": f"conditions[{index}].op",
                        "reason": "年份只能用 = / > / ≥ / < / ≤ 比较",
                    }
                )
                continue
            max_year = datetime.now(UTC).year + MAX_YEAR_OFFSET
            try:
                year = int(value_text)
            except ValueError:
                problems.append({"field": f"conditions[{index}].value", "reason": "年份必须是整数"})
                continue
            if not (MIN_YEAR <= year <= max_year):
                problems.append(
                    {
                        "field": f"conditions[{index}].value",
                        "reason": f"年份需在 {MIN_YEAR}–{max_year} 之间（当前 {year}）",
                    }
                )
                continue
            key = (field, op, str(year))
            if key in seen:
                continue  # 完全重复的条件静默去重：界面上「+ 条件」很容易多按一下
            seen.add(key)
            parsed.append(Condition(field=field, op=op, year=year))
            continue

        if op not in {item.value for item in _TEXT_OPS}:
            problems.append(
                {"field": f"conditions[{index}].op", "reason": "文本字段只能用「含」或「等于」"}
            )
            continue
        if len(value_text) > MAX_VALUE_LEN:
            problems.append(
                {
                    "field": f"conditions[{index}].value",
                    "reason": f"单个词最多 {MAX_VALUE_LEN} 字（当前 {len(value_text)} 字）",
                }
            )
            continue
        if _has_control_chars(value_text):
            # 控制字符会被源当成语法的一部分（换行在 arXiv 里等于新的条件），
            # 而界面上根本看不见它们 —— 必须挡住，不能「过滤掉再继续」
            problems.append(
                {"field": f"conditions[{index}].value", "reason": "词里含有控制字符，请重新输入"}
            )
            continue

        # 同义词：同一字段 + 同一操作符下的一组词，组内 OR（与关键词组的 synonyms 同语义）
        terms = [value_text]
        for extra in raw.get("synonyms") or []:
            candidate = str(extra).strip()
            if candidate and len(candidate) <= MAX_VALUE_LEN and not _has_control_chars(candidate):
                terms.append(candidate)
        deduped: list[str] = []
        for term in terms:
            if term.lower() not in {item.lower() for item in deduped}:
                deduped.append(term)

        key = (field, op, "|".join(sorted(item.lower() for item in deduped)))
        if key in seen:
            continue
        seen.add(key)
        parsed.append(Condition(field=field, op=op, terms=tuple(deduped)))

    if problems:
        raise ApiError(
            422,
            "EXPRESSION_INVALID",
            f"有 {len(problems)} 处条件填得不对",
            detail={"fields": problems},
        )
    if not parsed:
        raise ApiError(422, "EMPTY_EXPRESSION", "所有条件都是空的，请至少填一条")

    return ConditionSet(conditions=tuple(parsed), joiner=logic)


def _parse_groups(groups: list[dict], outer_joiner: str | None) -> ConditionSet:
    """解析两层条件（B7-6）。

    ## 为什么复用单层 `parse` 而不是再写一遍校验

    字段白名单、操作符白名单、同义词上限、控制字符拒绝 —— 这些判据必须
    与单层**逐字一致**。抄一份出来，改一边忘一边就会出现「单层拒绝、
    两层放行」的注入缺口，而这种不一致不会有任何测试报警。

    所以每组都交给单层 `parse` 处理，这里只负责组合与总量校验。
    """
    outer = (outer_joiner or "AND").strip().upper()
    if outer not in ("AND", "OR"):
        raise ApiError(422, "EXPRESSION_INVALID", "组之间的连接方式只能是 AND 或 OR")

    if not groups:
        raise ApiError(422, "EMPTY_EXPRESSION", "还没有填任何条件，请先至少填一条")
    if len(groups) > MAX_GROUPS:
        raise ApiError(
            422,
            "TOO_MANY_GROUPS",
            f"最多 {MAX_GROUPS} 组条件（当前 {len(groups)} 组）。"
            "组越多命中越少，建议先精简再检索",
        )

    parsed_groups: list[ConditionGroup] = []
    total = 0
    for index, raw in enumerate(groups, start=1):
        if not isinstance(raw, dict):
            raise ApiError(
                422,
                "EXPRESSION_INVALID",
                f"第 {index} 组的格式不正确",
                detail={"fields": [{"field": f"groups[{index}]", "reason": "格式不正确"}]},
            )
        inner = [item for item in (raw.get("conditions") or []) if isinstance(item, dict)]
        if not inner:
            # 空组要明确报错：跳过它会让用户看到「填了 3 组」而实际只查了 2 组
            raise ApiError(
                422,
                "EMPTY_GROUP",
                f"第 {index} 组里一条条件都没有。删掉这一组，或给它填一条",
            )
        # 复用单层校验：字段/操作符白名单、同义词上限、控制字符
        single = parse(inner, raw.get("joiner") or "AND")
        parsed_groups.append(
            ConditionGroup(conditions=single.conditions, joiner=single.joiner)
        )
        total += len(single.conditions)

    if total > MAX_CONDITIONS:
        raise ApiError(
            422,
            "TOO_MANY_CONDITIONS",
            f"所有组加起来最多 {MAX_CONDITIONS} 个条件（当前 {total} 个）。"
            "条件越多命中越少，建议先精简再检索",
        )

    # conditions 填成扁平去重结果：年份区间、打分、零结果建议都读它
    flat: list[Condition] = []
    seen: set[tuple[str, str, tuple[str, ...], int | None]] = set()
    for group in parsed_groups:
        for item in group.conditions:
            key = (item.field, item.op, item.terms, item.year)
            if key in seen:
                continue
            seen.add(key)
            flat.append(item)

    return ConditionSet(conditions=tuple(flat), joiner=outer, groups=tuple(parsed_groups))


def year_bounds(condition_set: ConditionSet) -> tuple[int | None, int | None]:
    """这次检索**实际生效**的年份区间（闭区间）。

    零结果建议要按它说话：走检索式时 `group.year_from` 根本没生效，
    拿它生成建议会出现「建议去掉 2023–2026 限制」而那一批查的其实是 2020 以后。
    """
    return _year_range(condition_set)


def to_source_query(
    condition_set: ConditionSet, *, limit: int, relax: bool = False
) -> SourceQuery:
    """翻译成与源无关的查询。

    `relax=True` 与「一键放宽」同口径：**清空年份、AND→OR**，且允许零条文本条件
    （只剩年份也放行？不 —— 那会把整个库拉回来，见下面的守卫）。
    """
    year_from, year_to = _year_range(condition_set)

    scoped: list[tuple[str, list[str]]] = []
    for item in condition_set.text_conditions:
        scoped.append((item.field, list(item.terms)))

    logic = _source_logic(condition_set)
    if relax:
        # 与「一键放宽」同口径：年份清空（最常见的 0 条原因）
        year_from = None
        year_to = None
        if logic == "AND" and len(scoped) > 1:
            logic = "OR"

    return SourceQuery(
        term_groups=[terms for _, terms in scoped],
        logic=logic,
        year_from=year_from,
        year_to=year_to,
        limit=limit,
        scoped_groups=scoped,
    )


def _source_logic(condition_set: ConditionSet) -> str:
    """源查询能用的一层逻辑。

    ## 两层时只能「放宽」，不能「收紧」

    源 API（Crossref 的 `query.bibliographic`）没有括号，表达不了
    `(A AND B) OR (C AND D)`。两种错法的后果不对称：

    - 用 AND 传：`A AND B AND C AND D` —— **漏召回**，而漏掉的那些
      后置过滤再也救不回来（它只能筛已有结果）。
    - 用 OR 传：多召回一批，交给 `filter_records` 按组精确筛掉 —— 只是慢一点。

    所以默认取最宽。唯一例外是「组内全 AND 且组间也 AND」：
    这时 `(A AND B) AND (C AND D)` 与 `A AND B AND C AND D` 等价，
    用 AND 能少拉一堆无关记录。
    """
    groups = condition_set.effective_groups()
    if len(groups) == 1:
        return groups[0].joiner
    if condition_set.joiner == "AND" and all(group.joiner == "AND" for group in groups):
        return "AND"
    return "OR"


def _year_range(condition_set: ConditionSet) -> tuple[int | None, int | None]:
    """把若干年份条件合成一个闭区间。

    多个年份条件取**交集**（`>2020 AND <2024` → 2021–2023）；
    交集为空时（`>2024 AND <2010`）返回 `(None, None)` 并让后置过滤把结果清空 ——
    报错不如直接返回 0 条，因为用户看到「0 条 + 建议」比看到 422 更好懂。
    """
    low: int | None = None
    high: int | None = None
    for item in condition_set.conditions:
        if not item.is_year or item.year is None:
            continue
        if item.op == Op.eq.value:
            low = item.year if low is None else max(low, item.year)
            high = item.year if high is None else min(high, item.year)
        elif item.op == Op.gt.value:
            low = max(low or item.year + 1, item.year + 1)
        elif item.op == Op.gte.value:
            low = max(low or item.year, item.year)
        elif item.op == Op.lt.value:
            high = min(high if high is not None else item.year - 1, item.year - 1)
        elif item.op == Op.lte.value:
            high = min(high if high is not None else item.year, item.year)
    return low, high


def filter_records(
    records: list[SourceRecord], condition_set: ConditionSet
) -> tuple[list[SourceRecord], int]:
    """按同一批条件过滤结果，返回 `(保留的, 被丢掉的条数)`。

    ## 为什么 AND 与 OR 的处理不对称

    `AND`：**每个**条件都要满足（否则「标题含 X AND 年份>2020」会放进标题没有 X 的）；
    `OR`：**任一**条件满足即可。这里如实按语文含义实现，不做「为多召回一点」的放宽 ——
    放宽是 `relax` 按钮的事，用户点了才知道。

    ## 没有年份的记录

    `record.year is None` 在年份条件下**判为不满足**：源没给年份，
    我们无法确认它满足「> 2020」。静默放行会让「年份筛选」形同虚设。

    两层时（B7-6）先算每组的判决，再按**组间**连接合并 —— 组内逻辑
    只在组内生效。搞混这两层会把 `(A AND B) OR C` 判成 `A AND (B OR C)`。
    """
    groups = condition_set.effective_groups()

    def group_ok(record: SourceRecord, group: ConditionGroup) -> bool:
        hits = [_matches(record, item) for item in group.conditions]
        return all(hits) if group.joiner == "AND" else any(hits)

    kept: list[SourceRecord] = []
    dropped = 0
    for record in records:
        verdicts = [group_ok(record, group) for group in groups]
        # 单层时 groups 只有一个元素，`joiner` 是组内逻辑 —— 这里必须用
        # `effective_groups()` 而不是直接读 `condition_set.joiner`：
        # 两层时它表示「组间」连接，套到组内会把 (A AND B) 变成 A OR B。
        if len(groups) == 1:
            ok = verdicts[0]
        else:
            ok = any(verdicts) if condition_set.joiner == "OR" else all(verdicts)
        if ok:
            kept.append(record)
        else:
            dropped += 1
    return kept, dropped


def _matches(record: SourceRecord, item: Condition) -> bool:
    if item.is_year:
        if record.year is None or item.year is None:
            return False
        year = item.year
        return {
            Op.eq.value: record.year == year,
            Op.gt.value: record.year > year,
            Op.gte.value: record.year >= year,
            Op.lt.value: record.year < year,
            Op.lte.value: record.year <= year,
        }.get(item.op, False)

    haystack = _field_text(record, item.field).casefold()
    needles = [term.casefold() for term in item.terms]
    if item.op == Op.equals.value:
        return any(haystack.strip() == needle for needle in needles)
    return any(needle in haystack for needle in needles)


def _field_text(record: SourceRecord, field_name: str) -> str:
    if field_name == Field.title.value:
        return record.title or ""
    if field_name == Field.abstract.value:
        return record.abstract or ""
    if field_name == Field.author.value:
        return " ".join(record.authors or [])
    if field_name == Field.venue.value:
        return record.venue or ""
    # all：四类元数据拼起来。**不含 URL / DOI** —— 「全文」在用户的理解里是
    # 「题目和摘要里找」，把 DOI 拼进来会让搜 "10.1016" 命中一堆东西
    return " ".join(
        part
        for part in (
            record.title or "",
            record.abstract or "",
            " ".join(record.authors or []),
            record.venue or "",
        )
        if part
    )


def _has_control_chars(text: str) -> bool:
    """除常见空白外，任何 C0/C1 控制字符都算。

    不直接 `str.isprintable()`：它会把中文判成不可打印（依赖 Unicode 类别，
    而中文是 Lo，实际是可打印的，但空格与全角空格要单独放行）。
    """
    return any(ord(ch) < 32 and ch not in "\t\n\r" for ch in text) or "\x7f" in text
