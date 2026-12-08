"""校验 `file_key` → `document_attachments` 迁移的完整性（B3-28）。

## 这个脚本验什么

迁移 `0028` 把 `documents.file_key`（旧的原文字段）同步成
`document_attachments` 里 `kind='fulltext'` 的一行。漏迁的症状很隐蔽：

- 附件列表显示「没有原文」
- 但阅读器仍能打开（它读旧的 `file_key`）

同一篇文献，列表说没有、点开却有 —— 用户不会报错，只会觉得「这软件有点怪」。
所以这里逐篇核对**两条指针指向同一个文件**，并且那个文件真的在磁盘上。

## 「能打开」的四条判据

对每一篇有原文的文献：

1. `documents.file_key` 非空
2. 附件表里存在 `kind='fulltext'` 的行
3. 两处的 `file_key` **完全一致**（不一致说明双写漂了）
4. `storage.resolve(file_key)` 指向真实存在的文件

四条全过才算「能打开」。只查前两条会漏掉「表里对、盘上没文件」的情况 ——
那是最容易发生的一种（附件记录建了，但迁移时文件没跟着搬）。

## 幂等校验

同一个 `document_id` 出现多条 `kind='fulltext'` 是重复插入（0028 回填
无条件 INSERT 的后果）。脚本会单独报出来。

## 用法

    # 读演示库（默认）
    python backend/scripts/check_file_key_migration.py

    # 指定库
    python backend/scripts/check_file_key_migration.py --db data/scia_demo.sqlite3

    # 只统计不回显每篇
    python backend/scripts/check_file_key_migration.py --quiet

退出码：0 = 全部通过；1 = 有缺失/漂移/重复/文件不存在。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

#: 仓库根（backend/ 的上一级）
REPO_ROOT = Path(__file__).resolve().parents[2]


def _storage_root() -> Path:
    """存储根目录。

    优先读环境变量 `STORAGE_DIR`（与 `app.core.config` 同一口径），
    否则用默认的 `backend/storage`。不 import settings 是为了让脚本
    能在「装了依赖但配置不全」的机器上也能跑 —— 它只是核对数据。
    """
    import os

    raw = os.environ.get("STORAGE_DIR")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[1] / "storage"


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 file_key → 附件表的迁移完整性")
    parser.add_argument("--db", default=str(REPO_ROOT / "data" / "scia_demo.sqlite3"))
    parser.add_argument("--quiet", action="store_true", help="只输出汇总")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[失败] 数据库不存在：{db_path}")
        return 1

    # 只读打开：这是校验脚本，绝不该改数据
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    storage_root = _storage_root()

    rows = conn.execute(
        "SELECT id, title, file_key, file_name "
        "FROM documents "
        "WHERE file_key IS NOT NULL AND file_key != '' "
        "ORDER BY created_at"
    ).fetchall()

    # 附件表里每篇的 fulltext 行
    attach = {}
    for doc_id, key, filename in conn.execute(
        "SELECT document_id, file_key, filename "
        "FROM document_attachments WHERE kind = 'fulltext'"
    ):
        attach.setdefault(doc_id, []).append((key, filename))

    print(f"数据库：{db_path}")
    print(f"存储根：{storage_root}")
    print(f"有原文的文献：{len(rows)} 篇")
    print()

    ok = 0
    problems: list[str] = []

    for doc_id, title, file_key, file_name in rows:
        short = (title or "（无标题）")[:40]
        entries = attach.get(doc_id, [])

        # ① 附件表有行
        if not entries:
            problems.append(f"[缺附件行] {short}  file_key={file_key}")
            continue

        # ② 不重复
        if len(entries) > 1:
            problems.append(
                f"[重复附件] {short}  有 {len(entries)} 条 fulltext（迁移被跑了不止一次）"
            )
            continue

        attach_key, attach_name = entries[0]

        # ③ 两处 file_key 一致
        if attach_key != file_key:
            problems.append(
                f"[指针漂移] {short}\n"
                f"    documents.file_key = {file_key}\n"
                f"    attachments.file_key = {attach_key}"
            )
            continue

        # ④ 文件真的在盘上
        path = storage_root / file_key
        if not path.is_file():
            problems.append(f"[文件不存在] {short}  {path}")
            continue

        ok += 1
        if not args.quiet:
            size_kb = path.stat().st_size / 1024
            print(f"  ✓ {short:<42} {size_kb:>8.1f} KB  {attach_name or '—'}")

    print()
    print(f"可打开：{ok} / {len(rows)}")

    if problems:
        print()
        print(f"问题 {len(problems)} 处：")
        for item in problems:
            print(f"  ✗ {item}")
        return 1

    if ok != len(rows):
        print("[失败] 统计不一致（这不该发生，请检查脚本）")
        return 1

    print("全部通过：每篇的两处指针一致，且文件都在盘上。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
