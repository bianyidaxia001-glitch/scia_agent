"""实验记录的修改留痕（B5-22）。

## 只记「改了哪些字段」，不存全量快照

一条记录改 30 次、每次存一份快照，`revisions` 会长到几百 KB，而读它时
99% 的时间只看最新几条。更糟的是**快照会让人上瘾**：「既然存了全量，不如加个
'恢复到第 7 版'」——那就变成一套版本控制系统，而这个模块的目标只是让用户
在看到一条记录时能回答「上次谁改了什么」。

所以每条只有四项：**什么时候、谁、动了哪几个字段、一句话摘要**。
想知道「原来是什么」看记录本身的当前值即可 —— 实验数据改错了应该重测，
而不是从历史里恢复一个旧值（那会让你分不清手里的数据是哪一版）。

## 为什么不复用 `AuditLog`

`audit_logs` 是**运维审计**：记的是「谁调了哪个接口」，面向管理员追责，
字段是 action / target / actor / request。它的粒度是请求，不是字段：
用户在编辑弹窗里改了标题与指标，那是一次请求，审计里只有一行，看不出改了哪几项。

两份记录的读者不同（管理员 vs 实验本人），生命周期也不同（审计要留很久，
留痕只看最近几十条）。合并会让两边都不好用。

## 为什么 `by_name` 存快照

用户改名或离职后，`by_id` 还能 join 出人，但那已经是「现在叫什么」。
留痕要回答的是「**当时**是谁改的」，所以名字要抄一份 —— 与 `paper_versions`
同一个取舍。

## 为什么要有上限

不改上限的话，一个反复调参的下午能产生几百条。`MAX_REVISIONS` 只保留最近
50 条：更早的改动已经不影响「这条记录现在对不对」，而它们会让
`PATCH` 的响应体越来越大（每次写都返回整条记录）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models.user import User

#: 保留最近多少条。见模块 docstring 最后一段。
MAX_REVISIONS = 50

#: 字段 → 展示名。**顺序即展示顺序**：用户先看标题与状态，再看数据。
#:
#: `metrics_key` 刻意不在表里：它是从 `metrics` 派生出来的检索键，
#: 用户没动过它。放进来会让「只改了一项指标」变成「改了指标、指标键」两处。
FIELD_LABELS: dict[str, str] = {
    "title": "标题",
    "status": "状态",
    "topic_plan_id": "选题方案",
    "conditions": "工艺条件",
    "metrics": "指标",
    "steps": "执行步骤",
    "sections": "结构化区块",
    "figure_refs": "图表",
    "notes": "备注",
}

#: 派生字段：随别的字段变化，永远不单独记。
DERIVED_FIELDS = frozenset({"metrics_key"})


def _canonical(value: Any) -> str:
    """把值序列化成可比较的字符串。

    用它判「有没有变」，而不是 `!=`：
    `dict` / `list` 的 `!=` 对键顺序敏感 —— 前端把 `conditions` 从
    `{"功率": 200, "速度": 800}` 重排成 `{"速度": 800, "功率": 200}` 会被判成修改，
    于是用户「打开弹窗、什么都没动、点保存」就留下一条留痕。
    """
    import json

    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def diff_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """比出真正改了的字段名（按 `FIELD_LABELS` 的顺序返回）。

    `after` 里没有的键不参与比较 —— 那是「本次没提交这个字段」，
    不是「把它改成了 None」。这个区分靠 `model_dump(exclude_unset=True)` 保证。
    """
    changed: list[str] = []
    for field in FIELD_LABELS:
        if field not in after:
            continue
        if _canonical(before.get(field)) != _canonical(after.get(field)):
            changed.append(field)
    return changed


def summarize(fields: list[str]) -> str:
    """一句话摘要：「改了 标题、指标」。

    超过 3 个字段时只列前两个 + 「等 N 项」——
    全列出来在列表里会被截断，而截断后看不出改了哪几项，还不如主动收敛。
    """
    labels = [FIELD_LABELS.get(f, f) for f in fields]
    if not labels:
        return ""
    if len(labels) <= 3:
        return f"改了 {'、'.join(labels)}"
    return f"改了 {'、'.join(labels[:2])} 等 {len(labels)} 项"


def make_entry(*, user: User, fields: list[str], at: datetime | None = None) -> dict[str, Any]:
    """生成一条留痕。调用方负责判断 `fields` 非空。"""
    stamp = (at or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    return {
        "at": stamp,
        "by_id": str(user.id),
        "by_name": (user.full_name or user.username or user.email or "").strip(),
        "fields": fields,
        "summary": summarize(fields),
    }


def append_revision(
    existing: list[dict[str, Any]] | None,
    entry: dict[str, Any],
) -> list[dict[str, Any]]:
    """把新条目接到末尾并裁到上限。

    ## 为什么追加到末尾而不是插到开头

    读的时候从后往前取最新几条（`slice(-5)`），而存储保持时间正序 ——
    与 `steps` / `attachments` 的顺序口径一致，也让「导出成 changelog」时
    不需要反转。
    """
    rows = list(existing or [])
    rows.append(entry)
    if len(rows) > MAX_REVISIONS:
        # 只留最近 MAX_REVISIONS 条。被裁掉的是最早的改动 ——
        # 「这条记录现在对不对」不依赖它们。
        rows = rows[-MAX_REVISIONS:]
    return rows


def to_display(rows: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """取最近 `limit` 条，时间倒序（最新的在最上面）。

    后端不给全量：前端只有一栏的宽度，50 条会把它撑成一堵墙。
    需要全量时另有 `GET /{id}/revisions`。
    """
    tail = list(rows or [])[-limit:]
    return list(reversed(tail))
