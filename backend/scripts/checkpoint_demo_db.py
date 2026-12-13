#!/usr/bin/env python
"""把演示库的 WAL 合回主库。**提交 `data/scia_demo.sqlite3` 之前必须跑一次。**

## 不跑会怎样（2026-12-13 实测）

演示库开着 WAL 模式（`journal_mode=wal`）。SQLite 的写入先进 `-wal`，
主库文件 `.sqlite3` 要等 checkpoint 才更新。而 git **只跟踪 `.sqlite3`**，
`-wal` / `-shm` 都被忽略。

于是出现这种局面：

    git status data/           → 干净
    实际库里                    → 刚改过（改动在 4.1 MB 的 -wal 里）

后果有两个，都很隐蔽：

1. **提交上去的库是旧的。** 别人 clone 下来看到的是改动前的数据，
   而你以为已经提交了「修好的数据」。
2. **`git checkout` 恢复不了。** M2 那次误删 54 条选题后执行
   `git checkout <commit> -- data/scia_demo.sqlite3`，查出来仍是 0 条 ——
   因为 `-wal` 里留着删除记录，读的时候 WAL 优先于主库。
   当时是靠 `git show <commit>:库文件 > 临时文件` + **手工删掉 -wal/-shm** 才救回来。

## 为什么要先停后端

`wal_checkpoint(TRUNCATE)` 在有其他连接持锁时会返回 `busy=1` 并只做部分 checkpoint。
本项目的后端（uvicorn）常驻持有连接，所以：

    # 停后端（Windows）
    taskkill /F /PID <8000 端口对应的 pid>
    python backend/scripts/checkpoint_demo_db.py
    # 再启动后端

`--force` 会尝试在不停后端的情况下 checkpoint，但只适合「确认没有写入」的场景
（例如只是读了一遍库）。**提交前请用默认模式。**

用法：

    python backend/scripts/checkpoint_demo_db.py            # 检查 + checkpoint
    python backend/scripts/checkpoint_demo_db.py --check    # 只报告，不 checkpoint（不停后端也能跑）
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "scia_demo.sqlite3"


def wal_size() -> int:
    wal = DB.with_name(DB.name + "-wal")
    return wal.stat().st_size if wal.is_file() else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="把演示库的 WAL 合回主库")
    ap.add_argument("--check", action="store_true", help="只检查 WAL 大小，不执行 checkpoint")
    args = ap.parse_args()

    if not DB.is_file():
        print(f"✗ 演示库不存在：{DB}")
        return 1

    before = wal_size()
    print(f"演示库：{DB}")
    print(f"主库：{DB.stat().st_size / 1048576:.2f} MB")
    print(f"WAL ：{before / 1048576:.2f} MB")

    if args.check:
        if before > 0:
            print("\n⚠ WAL 非空 —— 主库文件不含最新写入，现在提交会提交旧数据。")
            print("   停掉后端后跑：python backend/scripts/checkpoint_demo_db.py")
            return 1
        print("\n✓ WAL 已空，主库是最新的")
        return 0

    try:
        conn = sqlite3.connect(DB)
    except sqlite3.Error as exc:
        print(f"✗ 打不开演示库：{exc}")
        return 1
    try:
        busy, log_pages, checkpointed = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        print(f"\ncheckpoint 结果：busy={busy} log={log_pages} checkpointed={checkpointed}")
        if busy:
            print("✗ 有连接持锁，只做了部分 checkpoint。**先停后端再跑。**")
            return 1
        # 核对业务数据没被动过（checkpoint 只搬数据，不该改行数）
        docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        orgs = conn.execute("SELECT COUNT(*) FROM organizations").fetchone()[0]
        users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"  documents={docs} organizations={orgs} users={users} integrity={integrity}")
        if integrity != "ok":
            print("✗ integrity_check 不是 ok，先别提交")
            return 1
    finally:
        conn.close()

    after = wal_size()
    print(f"WAL 现在是：{after / 1048576:.2f} MB")
    if after > 0:
        print("⚠ WAL 仍非空（可能有连接在读）。确认没有后端在跑再重试。")
        return 1
    print("\n✓ 已合并到主库，现在可以提交 data/scia_demo.sqlite3")
    return 0


if __name__ == "__main__":
    sys.exit(main())
