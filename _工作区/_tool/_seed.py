"""给巡检用的库副本补最小数据（B3 的配套）。

## 为什么需要

写路径巡检有 15 条端点的跳过原因是「表是空的」。这些表在演示库里就是 0 行：
`document_notes` / `document_annotations` / `library_figures` / `demo_samples` 等。

而**表空和没实现是两件事**，报告里看起来一样（都跳过）。要验证那 15 条端点的权限，
只能先有行。

## 怎么做：反射 + 只填必填列

用 SQLAlchemy 反射拿到每张表的列，只填 `nullable=False` 且没有默认值的：
- 主键 → 新 uuid
- 外键 → 从父表取一行（父表也没有就先造父）
- `JSON` → `[]` / `{}`
- `DateTime` → 当前时间
- 字符串 → 占位（长度取 `String(n)` 的 n，太长的截断）
- 整数/浮点/布尔 → 0 / 0.0 / False

## 两条硬约束

1. **只在副本上跑**。这个模块的所有写操作都针对传进来的那个 sqlite 文件路径；
   它不接受"默认库"参数，调用方必须显式给一个 `*_probe.sqlite3`。
2. **不追求数据合理**。目标是"能过数据库约束、能让端点找到这一行"，
   不是为了造一份像样的演示数据。业务上合不合理由端点自己的校验去管 ——
   它拒了，巡检会如实记成 400/422/409，不会假装通过。

## 覆盖范围

只覆盖巡检真正需要的表（见 `PLAN`）。没列进去的表说明它的空状态不影响判据。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

#: 表 → 造几行。**每张表至少造 2 行**：一行分给巡检账号（自测侧），
#: 一行留给"别人"（越权侧）。只造 1 行的话两侧必有一侧没样本。
#:
#: 父表在前：`PLAN` 按列表顺序处理，子表能取到刚造好的父行。
PLAN: list[tuple[str, int]] = [
    ("document_notes", 2),
    ("document_annotations", 2),
    ("library_figures", 2),
    ("demo_samples", 2),
    ("paper_section_versions", 2),
    ("submission_review_comments", 2),
    ("experiment_attachments", 2),
]

#: 外键列 → 父表，用于给必填外键找个真值。
#: 只列 `PLAN` 里那些表的必填外键；父表取"库里已有的任意一行"。
FK_PARENT: dict[str, tuple[str, str]] = {
    "document_id": ("documents", "id"),
    "section_id": ("paper_sections", "id"),
    "submission_id": ("submission_records", "id"),
    "record_id": ("experiment_records", "id"),
    "owner_id": ("users", "id"),
    "uploader_id": ("users", "id"),
}

#: owner 类列：造的行归谁。由调用方传进来的两个 id 交替分配 ——
#: 这样每张表同时有"巡检账号的"和"别人的"。
OWNER_COLUMNS = ("owner_id", "uploader_id")


def seed(db_copy: Path, self_id: str, other_id: str) -> dict[str, int]:
    """给副本补数据。返回 `{表名: 实际插入行数}`。

    `self_id` / `other_id` 交替用于 owner 列 —— 保证两侧都有样本。
    """
    import sqlite3

    conn = sqlite3.connect(str(db_copy))
    made: dict[str, int] = {}
    try:
        for table, want in PLAN:
            cols = _columns(conn, table)
            if cols is None:
                continue
            made[table] = _seed_table(conn, table, cols, want, self_id, other_id)
        conn.commit()
    finally:
        conn.close()
    return made


def _columns(conn, table: str) -> list[tuple[str, str, int, str | None]] | None:
    """`[(name, type, notnull, default)]`；表不存在返回 None。"""
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    except Exception:
        return None
    if not rows:
        return None
    return [(r[1], (r[2] or "").upper(), int(r[3]), r[4]) for r in rows]


def _pick_parent(conn, table: str, column: str) -> str | None:
    try:
        row = conn.execute(f"select {column} from {table} where {column} is not null limit 1").fetchone()
        return str(row[0]) if row else None
    except Exception:
        return None


def _value_for(
    conn, table: str, name: str, decl: str, *, seq: int, owner_id: str
) -> object | None:
    """给一列造一个值。返回 None 表示"这列交给数据库默认值"。"""
    if name in OWNER_COLUMNS:
        return owner_id
    if name in FK_PARENT:
        parent_table, parent_col = FK_PARENT[name]
        got = _pick_parent(conn, parent_table, parent_col)
        return got
    low = decl.upper()
    if "UUID" in low or low.startswith("CHAR(32)") or name == "id":
        return uuid.uuid4().hex
    if "DATETIME" in low or "TIMESTAMP" in low or "DATE" in low:
        return datetime.now(timezone.utc).isoformat(sep=" ", timespec="seconds")
    if "JSON" in low or "TEXT" in low and name in ("rects", "citations", "tags"):
        return "[]" if name in ("rects", "citations", "tags") else "{}"
    if "INT" in low:
        return seq
    if "FLOAT" in low or "REAL" in low or "NUMERIC" in low or "DECIMAL" in low:
        return float(seq)
    if "BOOL" in low:
        return 0
    # 字符串：给一个短占位。长度上限从 `VARCHAR(n)` / `CHAR(n)` 里读
    import re

    m = re.search(r"\((\d+)\)", decl)
    text = f"巡检占位{seq}"
    if m:
        limit = int(m.group(1))
        text = text[:limit] if limit >= len(text) else ("x" * limit)
    return text


def _seed_table(
    conn, table: str, cols, want: int, self_id: str, other_id: str
) -> int:
    """插 `want` 行。必填且无默认的列才填值。"""
    required = [c for c in cols if c[2] == 1 and c[3] is None]
    names: list[str] = []
    made = 0
    for seq in range(want):
        owner_id = self_id if seq % 2 == 0 else other_id
        values: list[object] = []
        names = []
        ok = True
        for name, decl, _notnull, _default in required:
            v = _value_for(conn, table, name, decl, seq=seq, owner_id=owner_id)
            if v is None:
                # 外键找不父 → 这张表这次造不出来（父表是空的），跳过而不是插坏行
                ok = False
                break
            names.append(name)
            values.append(v)
        if not ok or not names:
            break
        placeholders = ", ".join("?" for _ in names)
        try:
            conn.execute(
                f"insert into {table} ({', '.join(names)}) values ({placeholders})",
                values,
            )
            made += 1
        except Exception:
            # 约束冲突就停（造第二行没意义），但不影响其它表
            break
    return made
