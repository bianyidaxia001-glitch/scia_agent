"""样本构造器：给「需要真实 id 的脚本」共用（B5）。

## 为什么抽出来

`_smoke_param_get.py` 的样本选取逻辑改过三次，每次都是同一个坑：

| 版本 | 做法 | 踩到什么 |
|---|---|---|
| v1 | 按参数名共用一张表 | `/submissions/{record_id}` 拿到 `experiment_records` 的 id → 一堆假 404 |
| v2 | 按路径前缀 | `/papers/{draft_id}` 与 `/papers/sections/{section_id}` 同前缀 → 又串了 |
| v3 | 正则优先 + 前缀兜底 + **优先本人数据** | 才稳定 |

第 v3 步那个「优先本人」还引出一条更重要的结论：

> **取了别人的行，404 永远有两种解释（权限隔离 / 真缺陷），无法区分。**
> 这种测试等于没测。

所以这里把「是谁的数据」做成**返回值的一部分**（`Sample.owner`），
让调用方自己决定怎么用：
- 只读巡检要 `owner="self"`（404 才能定罪）；
- 写路径越权巡检要 `owner="other"`（期望 403/404 才证明权限生效）。

## 两种用法

```python
from _samples import SampleBook

book = SampleBook.open(DB, admin_id=me_id)   # 只读打开
s = book.pick("/api/v1/papers/{draft_id}", "draft_id", want="other")
if s is None:
    ...  # 没有别人的样本，这条端点只能跳过
print(s.value, s.table, s.owner)             # owner ∈ {"self", "other"}
```

## ⚠️ 一条硬约定

**只读打开数据库**（`mode=ro`）。这个模块被只读巡检与写路径巡检共用，
但它自己**永远不写库** —— 写路径巡检也不靠它写，靠打 HTTP 端点
（且在库副本上跑，见 `_smoke_write_path.py`）。
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

#: `want` 的取值：
#: - `self`  —— 只要属于这个用户的（只读巡检用；拿不到就跳过，不退而求其次）
#: - `other` —— 只要**不**属于这个用户的（写路径越权巡检用）
#: - `any`   —— 都行（探索性用途，结果会带上真实 owner）
Want = Literal["self", "other", "any"]

Owner = Literal["self", "other"]


@dataclass(frozen=True)
class Sample:
    """一条可用作路径参数的样本。"""

    value: str
    """填进 URL 的值（SQLite 的 uuid 存成无连字符 hex，原样使用）。"""

    table: str
    """来自哪张表。写进报告，便于人核对。"""

    owner: Owner
    """`self` = 属于查询时给的那个用户；`other` = 不属于。"""

    shared: bool = False
    """这张表**没有 owner 列**，是全员共享的资源（图谱实体、演示样本）。

    共享资源不存在"我的/别人的"，所以：
    - 自测侧可以用它（证明端点活着）；
    - **越权侧不能用它** —— 拿一个共享 id 去写，测不出归属权限，
      只能测角色权限，而那不是这个脚本的判据。
    """

    @property
    def is_self(self) -> bool:
        return self.owner == "self"


@dataclass(frozen=True)
class Skip:
    """拿不到样本时的原因。**必须区分**，两种原因的下一步完全不同。"""

    reason: str
    detail: str = ""

    NO_ROWS = "库里无数据"
    NOT_AN_ID = "参数不是数据库 id"
    ONLY_SELF = "只有本人的样本"
    ONLY_OTHER = "只有别人的样本"

    def __str__(self) -> str:
        return f"{self.reason}（{self.detail}）" if self.detail else self.reason


# ---------------------------------------------------------------------------
# 路径 → 表 的映射
#
# **顺序有意义**：正则表先于前缀表，正则内部按「越具体越前」排列。
# `_smoke_param_get.py` 里那两份表是这里的来源，两边保持一致；
# 改动时只改这里，让那边 import 过去（见文件末尾的 `__all__`）。
# ---------------------------------------------------------------------------

SAMPLE_BY_REGEX: list[tuple[str, str, str]] = [
    (r"^/api/v1/papers/sections/\{[^}]+\}", "paper_sections", "id"),
    (r"^/api/v1/papers/\{[^}]+\}", "paper_drafts", "id"),
    (r"^/api/v1/qa/sessions/\{[^}]+\}", "qa_sessions", "id"),
    (r"^/api/v1/qa/citations/\{[^}]+\}", "document_chunks", "id"),
    (r"^/api/v1/search/batches/\{[^}]+\}", "search_runs", "id"),
    (r"^/api/v1/search/keyword-groups/\{[^}]+\}", "keyword_groups", "id"),
    (r"^/api/v1/pdf_images/", "documents", "id"),
    (r"^/api/v1/rag/documents/", "documents", "id"),
    (r"^/api/v1/translate/segments/", "documents", "id"),
    (r"^/api/v1/library/documents/", "documents", "id"),
]

SAMPLE_BY_PREFIX: list[tuple[str, str, str]] = [
    ("/domain/graph/entities/", "graph_entities", "id"),
    ("/domain/plans/", "experiment_plans", "id"),
    ("/experiment-records/", "experiment_records", "id"),
    ("/library/documents/", "documents", "id"),
    ("/library/attachments/", "document_attachments", "id"),
    ("/mentor/attachments/", "document_attachments", "id"),
    ("/mentor/students/", "users", "id"),
    ("/admin/mentor/students/", "users", "id"),
    ("/reviews/", "reviews", "id"),
    ("/papers/drafts/", "paper_drafts", "id"),
    ("/ideas/", "ideas", "id"),
    ("/briefs/", "briefs", "id"),
    ("/jobs/", "jobs", "id"),
    ("/agents/runs/", "agent_runs", "id"),
    ("/search/runs/", "search_runs", "id"),
    ("/submissions/", "submission_records", "id"),
    ("/achievements/scripts/", "achievement_scripts", "id"),
    ("/achievements/", "achievements", "id"),
    ("/demo-samples/", "demo_samples", "id"),
    ("/figures/", "library_figures", "id"),
    # B3 补：写路径巡检会打到这些，原表里缺
    ("/admin/users/", "users", "id"),
    ("/domain/graph/relations/", "graph_relations", "id"),
    ("/domain/graph/merges/", "graph_merge_mappings", "id"),
    ("/domain/graph/entities/", "graph_entities", "id"),
    ("/library/notes/", "document_notes", "id"),
    ("/library/annotations/", "document_annotations", "id"),
    ("/library/projects/", "research_projects", "id"),
    ("/library/saved-searches/", "saved_searches", "id"),
    ("/qa/attachments/", "qa_attachments", "id"),
    ("/mentor/feedback/", "mentor_feedback", "id"),
    ("/mentor/inbox/", "mentor_feedback", "id"),
    ("/submissions/", "submission_records", "id"),
    ("/interventions/", "interventions", "id"),
    ("/experiments/", "ab_experiments", "id"),
    ("/iterations/", "iteration_logs", "id"),
]


def _match(path: str, table_hint: str | None = None) -> tuple[str, str] | None:
    """返回 `(表名, 列名)`。

    ## 为什么 hint 优先，而不是只作补充

    第一版把 hint 当"正则没命中时的兜底"，于是

        /api/v1/library/documents/{document_id}/attachments/{attachment_id}
                                    ^ hint=document_attachments

    被第一个正则 `^/api/v1/library/documents/` 命中，两个参数**都**解析成 `documents` ——
    自检里直接看到两个 id 一模一样（`5fc90419…` 出现两次）。后端当然 404。

    现在的规则：**给了 hint 且该表确实是这条路径上的实体，就直接用它。**
    安全性由 `PARENT_OF` 保证 —— 只有声明过父子关系（这些表确实会作为子资源
    出现在父路径下）才会走到这里，不会把任意参数名当表名。
    """
    p = path if path.startswith("/") else f"/{path}"

    # hint 明确指向一个「子资源表」→ 以它为准
    if table_hint and table_hint in PARENT_OF:
        column = "id"
        return table_hint, column

    for pattern, table, column in SAMPLE_BY_REGEX:
        if re.search(pattern, p):
            return table, column
    for prefix, table, column in SAMPLE_BY_PREFIX:
        if p.startswith("/api/v1" + prefix) or p.startswith(prefix):
            return table, column
    return None


#: 参数名 → 表名 的兜底映射。**只用于「同一路径里的第二个及之后的参数」**，
#: 主路径仍然由正则/前缀决定 —— 这是 v2「按参数名共用一张表」那次的教训：
#: `{record_id}` 在两张表里都叫 record_id，按名字判必然串。
PARAM_TABLE_HINTS: dict[str, str] = {
    "attachment_id": "document_attachments",
    "document_id": "documents",
    "draft_id": "paper_drafts",
    "section_id": "paper_sections",
    "version_id": "paper_section_versions",
    "review_id": "reviews",
    "idea_id": "ideas",
    "job_id": "jobs",
    "figure_id": "library_figures",
    "note_id": "document_notes",
    "annotation_id": "document_annotations",
    "group_id": "keyword_groups",
    "search_id": "saved_searches",
    "project_id": "research_projects",
    "session_id": "qa_sessions",
    "record_id": "experiment_records",
    "achievement_id": "achievements",
    "script_id": "achievement_scripts",
    "entity_id": "graph_entities",
    "relation_id": "graph_relations",
    "plan_id": "experiment_plans",
    "feedback_id": "mentor_feedback",
    "comment_id": "submission_review_comments",
    "user_id": "users",
    "student_id": "users",
    "submission_id": "submission_records",
    "mapping_id": "graph_merge_mappings",
    "intervention_id": "interventions",
    "sample_id": "demo_samples",
}


#: 越权测试要取「最私有」的那一行。
#:
#: ## 为什么（2026-12-10 实测）
#:
#: 巡检对 `POST /library/documents/{id}/notes` 报「越权成功 201」。
#: 查下来：演示库 202 篇文献里 **private 118 / team 81 / public 3**，
#: 而 `want="other"` 取的是"任意不属于我的" —— 大概率取到 team 的。
#:
#: 手工按可见性分档实测：
#:
#:     private  读详情=404  建笔记=404 DOCUMENT_NOT_FOUND   ← 权限正确
#:     team     读详情=200  建笔记=201                      ← 设计如此（共享文献，私人笔记）
#:     public   读详情=200  建笔记=201                      ← 同上
#:
#: 所以 201 **不是越权**，是取样取错了档。但如果不改，报告会在
#: 「201 越权？」和「404 正确」之间随机跳 —— 取样结果决定结论，这最糟。
#:
#: 修法：越权侧**优先取受保护最严的行**（这里是 `visibility='private'`）。
#: 能改到最私有的那行，才算越权；改不到，才证明权限生效。
#:
#: 表 → 排序表达式。只有真有「公开程度」字段的表才需要写。
PRIVATE_FIRST: dict[str, str] = {
    "documents": "case when visibility = 'private' then 0 else 1 end",
}

#: 子表 → (外键列, 父表)。用于**同一路径多个参数时保持层级一致**。
#:
#: ## 不加这张表会怎样（2026-12-10 实测）
#:
#: 写路径巡检第一版给每个 `{param}` **独立取样本**，于是
#: `/library/documents/{document_id}/attachments/{attachment_id}` 里，
#: 文献是 A 的、附件是 B 的 —— 后端按「附件必须属于这条文献」判定，
#: 返回 `ATTACHMENT_NOT_FOUND`，被误判成「端点坏了」。
#:
#: 三条这样的假缺陷，全是样本构造的问题，不是代码的问题。
#:
#: 正确的做法：先定父（文献），再**在该父下面**找子（附件）。
PARENT_OF: dict[str, tuple[str, str]] = {
    "document_attachments": ("document_id", "documents"),
    "paper_sections": ("draft_id", "paper_drafts"),
    "paper_section_versions": ("section_id", "paper_sections"),
    "submission_review_comments": ("submission_id", "submission_records"),
    "experiment_attachments": ("record_id", "experiment_records"),
    "mentor_feedback_attachments": ("feedback_id", "mentor_feedback"),
}

#: 参数名 → 表名 里那些「同一个 id 在两处出现」的情况，
#: 判断层级时用**表**而不是参数名（`record_id` 在实验记录与投稿记录里都有）。
class SampleBook:
    """一本「按路径取样本」的账。只读，不写库。"""

    def __init__(self, conn: sqlite3.Connection, user_id: str | None) -> None:
        self._conn = conn
        #: SQLite 里 `sa.Uuid` 存的是**无连字符 hex**，传带连字符的 str 永远查不到
        #: 且**断言会假通过**（AGENTS §5 记过）。这里统一去掉连字符。
        self._uid = (user_id or "").replace("-", "") or None
        self._has_owner_cache: dict[str, bool] = {}

    @classmethod
    def open(cls, db_path: Path, user_id: str | None) -> "SampleBook":
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        return cls(conn, user_id)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SampleBook":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- 内部 ---------------------------------------------------------------

    def _has_owner(self, table: str) -> bool:
        if table not in self._has_owner_cache:
            try:
                cols = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                self._has_owner_cache[table] = "owner_id" in cols
            except sqlite3.Error:
                self._has_owner_cache[table] = False
        return self._has_owner_cache[table]

    def _row(
        self, table: str, column: str, want: Want
    ) -> tuple[str, Owner] | None:
        """取一行，返回 `(值, owner)`。"""
        owner_col = self._has_owner(table)
        try:
            if want == "self":
                if not owner_col:
                    # 共享表：没有"我的"这个概念，但可以用（自测侧要证明端点活着）。
                    # 标 shared=True 让调用方知道这不是归属意义上的"自己的"。
                    row = self._conn.execute(
                        f"select {column} from {table} where {column} is not null limit 1"
                    ).fetchone()
                    return (str(row[0]), "other") if row else None
                if not self._uid:
                    return None
                row = self._conn.execute(
                    f"select {column} from {table} where {column} is not null "
                    f"and owner_id = ? limit 1",
                    (self._uid,),
                ).fetchone()
                return (str(row[0]), "self") if row else None

            if want == "other":
                if not owner_col or not self._uid:
                    # 没有 owner 列 = 全员共享（如 graph_entities / demo_samples），
                    # 不存在"别人的"，这类端点的写权限靠角色而非归属，交给调用方判
                    return None
                order = PRIVATE_FIRST.get(table)
                sql = (
                    f"select {column} from {table} where {column} is not null "
                    f"and owner_id is not null and owner_id != ?"
                )
                if order:
                    sql += f" order by {order}"
                sql += " limit 1"
                row = self._conn.execute(sql, (self._uid,)).fetchone()
                return (str(row[0]), "other") if row else None

            # any：优先本人（**这是 v3 的核心结论**），没有才退到任意行
            if owner_col and self._uid:
                row = self._conn.execute(
                    f"select {column} from {table} where {column} is not null "
                    f"and owner_id = ? limit 1",
                    (self._uid,),
                ).fetchone()
                if row:
                    return str(row[0]), "self"
            row = self._conn.execute(
                f"select {column} from {table} where {column} is not null limit 1"
            ).fetchone()
            if row is None:
                return None
            return str(row[0]), "other"
        except sqlite3.Error:
            return None

    # -- 对外 ---------------------------------------------------------------

    def pick(
        self, path: str, param: str, want: Want = "any"
    ) -> Sample | Skip:
        """给 `path` 里的 `{param}` 找一条样本。

        拿不到时返回 `Skip` 而不是 `None` —— **让调用方不得不处理原因**。
        早期版本返回 `None`，于是所有跳过都被打印成「缺样本」，
        分不清「库里没数据」和「这个参数根本不是 id」（B7 的由来）。
        """
        if param not in re.findall(r"\{(\w+)\}", path):
            # 传错了参数名 —— 这类错误必须响亮，不能静默取到一个无关的 id
            return Skip(Skip.NOT_AN_ID, f"{param} 不在 {path} 里")

        hint = PARAM_TABLE_HINTS.get(param)
        matched = _match(path, hint)
        if matched is None:
            return Skip(Skip.NOT_AN_ID, f"没有匹配的样本规则：{path}")

        table, column = matched
        got = self._row(table, column, want)
        if got is None:
            # 区分「表里没行」与「有行但都不满足 want」
            total = self._count(table, column)
            if total == 0:
                return Skip(Skip.NO_ROWS, f"{table}.{column} 查询为空")
            if want == "self":
                return Skip(Skip.ONLY_OTHER, f"{table} 有 {total} 行，但都不是本人的")
            if want == "other":
                return Skip(Skip.ONLY_SELF, f"{table} 有 {total} 行，但全是本人的")
            return Skip(Skip.NO_ROWS, f"{table}.{column} 查询为空")
        value, owner = got
        return Sample(
            value=value, table=table, owner=owner, shared=not self._has_owner(table)
        )

    def fill(self, path: str, want: Want = "any") -> tuple[str, list[Sample]] | Skip:
        """把一条路径里**所有** `{param}` 一次填好，返回 `(可请求的 URL, 用到的样本)`。

        ## 与 `pick` 的区别

        `pick` 一次只解决一个参数。对单参数路径够用，对多参数路径会出错：
        `/documents/{document_id}/attachments/{attachment_id}` 两个参数各自独立取，
        会拿到「A 的文献 + B 的附件」这种不存在的组合，后端 404，
        看起来像端点坏了。

        `fill` 保证**层级一致**：先定父，再在该父下面找子（见 `PARENT_OF`）。

        ## 顺序

        按路径里出现的顺序处理。父表总是出现在 URL 的前面
        （`/documents/{id}/attachments/{id}`），所以顺序处理天然正确。
        """
        params = re.findall(r"\{(\w+)\}", path)
        if not params:
            return path, []

        filled = path
        used: list[Sample] = []
        #: 已取到的父值：表名 → 值。子参数据此过滤。
        parent_values: dict[str, str] = {}

        # 先算出每个参数对应的表，才能知道「这个父后面还跟着子」
        plan: list[tuple[str, str, str]] = []
        for name in params:
            matched = _match(path, PARAM_TABLE_HINTS.get(name))
            if matched is None:
                return Skip(Skip.NOT_AN_ID, f"没有匹配的样本规则：{path}")
            plan.append((name, matched[0], matched[1]))

        for idx, (name, table, column) in enumerate(plan):
            # 下一个参数如果是**本表的子**，这个父就必须真的有子。
            # 否则会取到一个没有附件的文献，子参数退到无约束取法，
            # 层级又断了 —— 2026-12-10 实测三条假缺陷就是这么来的。
            child_req: tuple[str, str] | None = None
            if idx + 1 < len(plan):
                next_table = plan[idx + 1][1]
                link = PARENT_OF.get(next_table)
                if link is not None and link[1] == table:
                    child_req = (next_table, link[0])

            link = PARENT_OF.get(table)
            got: tuple[str, Owner] | None = None
            if link is not None:
                fk, parent_table = link
                parent_value = parent_values.get(parent_table)
                if parent_value is not None:
                    got = self._child_row(table, column, fk, parent_value, want)

            if got is None and child_req is not None:
                got = self._row_with_child(table, column, child_req[0], child_req[1], want)
            if got is None:
                got = self._row(table, column, want)
            if got is None:
                total = self._count(table, column)
                if total == 0:
                    return Skip(Skip.NO_ROWS, f"{table}.{column} 查询为空")
                if want == "self":
                    return Skip(Skip.ONLY_OTHER, f"{table} 有 {total} 行，但都不是本人的")
                if want == "other":
                    return Skip(Skip.ONLY_SELF, f"{table} 有 {total} 行，但全是本人的")
                return Skip(Skip.NO_ROWS, f"{table}.{column} 查询为空")

            value, owner = got
            filled = filled.replace("{" + name + "}", value)
            used.append(
                Sample(
                    value=value,
                    table=table,
                    owner=owner,
                    shared=not self._has_owner(table),
                )
            )
            parent_values[table] = value

        return filled, used

    def _row_with_child(
        self,
        table: str,
        column: str,
        child_table: str,
        child_fk: str,
        want: Want,
    ) -> tuple[str, Owner] | None:
        """取一行**且它确实有子行**。

        ## 为什么必须有这个

        `/documents/{document_id}/attachments/{attachment_id}` 的第一步是取一篇文献。
        202 篇里只有 11 篇有附件 —— 随手取一篇，大概率没附件，
        于是子参数只能退到"任意附件"，层级又断了。

        用 `EXISTS` 把"有子"作为取父的条件，一次查询解决，避免"取父→试子→换父"的循环。
        """
        owner_col = self._has_owner(table)
        try:
            sql = (
                f"select {column} from {table} "
                f"where {column} is not null "
                f"and exists (select 1 from {child_table} c "
                f"            where c.{child_fk} = {table}.{column})"
            )
            args: list[str] = []
            if want == "self" and owner_col and self._uid:
                sql += " and owner_id = ?"
                args.append(self._uid)
            elif want == "other" and owner_col and self._uid:
                sql += " and owner_id is not null and owner_id != ?"
                args.append(self._uid)
            sql += " limit 1"
            row = self._conn.execute(sql, args).fetchone()
            if row is None:
                return None
            value = str(row[0])
            owner: Owner = "other"
            if owner_col:
                owner = self._owner_of(table, value, column)
            return value, owner
        except sqlite3.Error:
            return None

    def _child_row(
        self,
        table: str,
        column: str,
        fk: str,
        parent_value: str,
        want: Want,
    ) -> tuple[str, Owner] | None:
        """在指定父资源下面取子行。取不到返回 None（交给调用方退到无约束取法）。"""
        owner_col = self._has_owner(table)
        try:
            sql = f"select {column} from {table} where {column} is not null and {fk} = ?"
            args: list[str] = [parent_value]
            if want == "self" and owner_col and self._uid:
                sql += " and owner_id = ?"
                args.append(self._uid)
            elif want == "other" and owner_col and self._uid:
                sql += " and owner_id is not null and owner_id != ?"
                args.append(self._uid)
            sql += " limit 1"
            row = self._conn.execute(sql, args).fetchone()
            if row is None:
                return None
            owner = self._owner_of(table, str(row[0]), column) if owner_col else "other"
            return str(row[0]), owner
        except sqlite3.Error:
            return None

    def _owner_of(self, table: str, value: str, column: str) -> Owner:
        try:
            row = self._conn.execute(
                f"select 1 from {table} where {column} = ? and owner_id = ?",
                (value, self._uid),
            ).fetchone()
            return "self" if row else "other"
        except sqlite3.Error:
            return "other"

    def _count(self, table: str, column: str) -> int:
        try:
            row = self._conn.execute(
                f"select count(*) from {table} where {column} is not null"
            ).fetchone()
            return int(row[0]) if row else 0
        except sqlite3.Error:
            return 0


__all__ = [
    "PARAM_TABLE_HINTS",
    "SAMPLE_BY_PREFIX",
    "SAMPLE_BY_REGEX",
    "Sample",
    "SampleBook",
    "Skip",
    "Want",
]
