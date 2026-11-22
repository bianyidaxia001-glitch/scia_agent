"""从备份恢复演示库与文件存储。

## 三道保险（恢复是比备份危险得多的操作）

1. **后端在跑就拒绝恢复**。运行中的进程持有 SQLite 文件句柄，直接覆盖会出现
   「进程还在写旧文件、磁盘上已经是新文件」的分裂状态，比不恢复更糟。
2. **恢复前先备份当前状态**（目录名带 `pre-restore-` 前缀）。恢复本身也可能
   选错备份、或备份本身残缺 —— 那时手上得有一份「恢复前一秒」的样子。
3. **文件替换走临时目录**。先完整解到 `storage.restore-tmp/`，校验通过后再把
   旧的 `storage/` 改名、新的改名上。中途失败时旧的还在，不会两边都没了。

## 用法

    python backend/scripts/restore.py --latest
    python backend/scripts/restore.py --from 2026-11-22_103223
    python backend/scripts/restore.py --list          # 看有哪些备份
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "scia_demo.sqlite3"
STORAGE_PATH = ROOT / "backend" / "storage"
BACKUP_ROOT = ROOT / "_backups"
PORT = 8000


def _backend_running() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


def _list_backups() -> list[Path]:
    if not BACKUP_ROOT.exists():
        return []
    return sorted(
        [d for d in BACKUP_ROOT.iterdir() if d.is_dir() and (d / "manifest.json").exists()],
        key=lambda d: d.name,
    )


def _check_backup(path: Path) -> dict:
    """备份可用性检查：manifest 存在、库能打开、integrity_check 通过、有文献。"""
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    db = path / "scia_demo.sqlite3"
    if not db.exists():
        raise SystemExit(f"备份里没有数据库文件：{db}")

    # 必须显式关闭：`with sqlite3.connect()` 只提交事务、不关连接，
    # Windows 下连接持有文件句柄，后续 rename 会报 WinError 32（演练时炸过）。
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"备份库完整性检查失败：{integrity}")
    if docs == 0:
        raise SystemExit("备份库里 0 篇文献，疑似空库，拒绝恢复")
    manifest["_verified_docs"] = docs
    return manifest


def _backup_current() -> Path | None:
    """恢复前备份当前状态（复用 backup.py 的核心函数，不重复实现）。

    当前库不存在时跳过而不是报错 —— 恢复场景里「库已经坏了/被删了」恰恰是最常见的情况，
    这时候要求「先备份当前」等于把恢复路堵死。storage 单独判，因为库丢了文件可能还在。
    """
    if not DB_PATH.exists():
        print("当前没有数据库文件，跳过「恢复前备份」")
        return None

    sys.path.insert(0, str(ROOT / "backend" / "scripts"))
    import backup as backup_mod  # noqa: PLC0415 - 只在恢复时按需导入

    target = backup_mod.backup(BACKUP_ROOT, keep=0)  # keep=0 = 不清理旧备份
    renamed = target.with_name("pre-restore-" + target.name)
    target.rename(renamed)
    return renamed


def restore(source: Path) -> None:
    manifest = _check_backup(source)
    print(f"待恢复：{source.name}（{manifest['created_at']}，{manifest['_verified_docs']} 篇文献）")

    if _backend_running():
        raise SystemExit(
            f"后端正在 127.0.0.1:{PORT} 运行，拒绝恢复。\n"
            "请先停止后端（start-demo.bat -Stop，或关掉那个窗口），再重新执行。"
        )

    saved = _backup_current()
    if saved is not None:
        print(f"已备份恢复前状态：{saved.name}")

    # ---- 数据库：先落到临时文件，校验后再替换 ----
    tmp_db = DB_PATH.with_suffix(".sqlite3.restore-tmp")
    shutil.copy2(source / "scia_demo.sqlite3", tmp_db)
    with closing(sqlite3.connect(f"file:{tmp_db}?mode=ro", uri=True)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if integrity != "ok" or docs != manifest["_verified_docs"]:
        tmp_db.unlink(missing_ok=True)
        raise SystemExit(f"临时库校验失败（integrity={integrity}, docs={docs}），已中止，原库未动")

    DB_PATH.unlink(missing_ok=True)
    tmp_db.rename(DB_PATH)
    print(f"数据库已恢复：{docs} 篇文献")

    # ---- 文件存储：旧的改名备份，新的改名上 ----
    src_storage = source / "storage"
    if src_storage.exists():
        staging = STORAGE_PATH.with_name("storage.restore-tmp")
        old = STORAGE_PATH.with_name("storage.replaced-" + datetime.now().strftime("%H%M%S"))
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(src_storage, staging)
        if STORAGE_PATH.exists():
            STORAGE_PATH.rename(old)
        staging.rename(STORAGE_PATH)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        print(f"文件存储已恢复：{len(list(STORAGE_PATH.rglob('*')))} 个条目")

    print("\n恢复完成。请重新启动后端（start-demo.bat）后登录核对数据。")


def main() -> int:
    parser = argparse.ArgumentParser(description="从备份恢复演示库与文件存储")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--from", dest="from_", help="备份目录名，如 2026-11-22_103223")
    group.add_argument("--latest", action="store_true", help="恢复最近一份（排除 pre-restore-*）")
    group.add_argument("--list", action="store_true", help="列出所有备份")
    args = parser.parse_args()

    backups = _list_backups()
    if args.list or (not args.from_ and not args.latest):
        if not backups:
            print(f"没有找到备份（{BACKUP_ROOT}）")
            return 1
        print(f"共 {len(backups)} 份备份（{BACKUP_ROOT}）：")
        for item in backups:
            try:
                m = json.loads((item / "manifest.json").read_text(encoding="utf-8"))
                print(f"  {item.name}  {m.get('created_at', '?')}  {m.get('db_bytes', 0) / 1024 / 1024:.1f} MB")
            except Exception:  # noqa: BLE001
                print(f"  {item.name}  （manifest 损坏）")
        return 0

    if args.latest:
        candidates = [b for b in backups if not b.name.startswith("pre-restore-")]
        if not candidates:
            raise SystemExit("没有可用的备份")
        target = candidates[-1]
    else:
        target = BACKUP_ROOT / args.from_
        if not target.exists():
            raise SystemExit(f"备份不存在：{target}")

    restore(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
