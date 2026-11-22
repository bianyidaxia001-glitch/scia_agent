"""备份演示库与文件存储。

## 为什么用 sqlite3 的 backup API，而不是复制文件

后端运行时 SQLite 的 page cache 里可能有未落盘的事务。直接 `copy` 拿到的可能
是「表结构是新的、索引还是旧的」这种不一致快照。`Connection.backup()` 会按页
一致性复制，**不中断服务**，也不会锁死写入。

## 备份目录结构

    _backups/
      2026-11-22_103500/
        scia_demo.sqlite3
        storage/            （PDF 与提取的图）
        manifest.json       （文件数、字节数、时间、来源路径）

`manifest.json` 不是多余的：恢复前可以先看它判断「这份备份里到底有什么」，
以及日后核对恢复是否完整（期望文件数 vs 实际文件数）。

## 用法

    python backend/scripts/backup.py              # 保留最近 7 份
    python backend/scripts/backup.py --keep 14    # 保留 14 份
    python backend/scripts/backup.py --dir D:/bak # 备份到别的盘（重要数据建议异地）
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path

#: 脚本在 backend/scripts/ 下，仓库根是上两层
ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "scia_demo.sqlite3"
STORAGE_PATH = ROOT / "backend" / "storage"
DEFAULT_BACKUP_ROOT = ROOT / "_backups"


def _dir_size(path: Path) -> tuple[int, int]:
    """返回 (文件数, 总字节数)。"""
    if not path.exists():
        return 0, 0
    files = [p for p in path.rglob("*") if p.is_file()]
    return len(files), sum(p.stat().st_size for p in files)


def backup(backup_root: Path, keep: int) -> Path:
    if not DB_PATH.exists():
        raise SystemExit(f"找不到数据库：{DB_PATH}")

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    target = backup_root / stamp
    target.mkdir(parents=True, exist_ok=False)

    # 1) SQLite 一致性快照（不锁库、不中断服务）
    dest_db = target / "scia_demo.sqlite3"
    # `with sqlite3.connect()` 只提交事务、不关连接；备份文件后续可能被移动或读取，
    # 连接不关会在 Windows 下持有句柄（另一处 restore 曾因此 WinError 32）。
    with closing(sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)) as src, closing(
        sqlite3.connect(dest_db)
    ) as dst:
        src.backup(dst)

    # 2) 文件存储（PDF / 图）整体复制
    db_files, db_bytes = _dir_size(STORAGE_PATH)
    if STORAGE_PATH.exists():
        shutil.copytree(STORAGE_PATH, target / "storage")

    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "db_path": str(DB_PATH),
        "db_bytes": dest_db.stat().st_size,
        "storage_path": str(STORAGE_PATH),
        "storage_files": db_files,
        "storage_bytes": db_bytes,
        "app_version": _app_version(),
    }
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    _prune(backup_root, keep)
    return target


def _app_version() -> str:
    """从 backend/app/core/config.py 读版本号；读不到就写 unknown，不影响备份。"""
    try:
        sys.path.insert(0, str(ROOT / "backend"))
        from app.core.config import get_settings  # noqa: PLC0415 - 仅在备份时按需导入

        return get_settings().APP_VERSION
    except Exception:  # noqa: BLE001 - 备份不该因为读版本失败而中断
        return "unknown"


def _prune(backup_root: Path, keep: int) -> list[str]:
    """只保留最近 keep 份（按目录名排序，名字带时间戳所以字典序=时间序）。"""
    dirs = sorted(
        [d for d in backup_root.iterdir() if d.is_dir() and (d / "manifest.json").exists()],
        key=lambda d: d.name,
    )
    removed = []
    for old in dirs[:-keep] if keep > 0 else []:
        shutil.rmtree(old, ignore_errors=True)
        removed.append(old.name)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description="备份演示库与文件存储")
    parser.add_argument("--keep", type=int, default=7, help="保留最近几份（默认 7）")
    parser.add_argument("--dir", default=str(DEFAULT_BACKUP_ROOT), help="备份根目录")
    args = parser.parse_args()

    root = Path(args.dir)
    root.mkdir(parents=True, exist_ok=True)

    target = backup(root, args.keep)
    files, size = _dir_size(target)
    print(f"备份完成：{target}")
    print(f"  {files} 个文件 / {size / 1024 / 1024:.2f} MB")
    print(f"  保留策略：最近 {args.keep} 份（在 {root}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
