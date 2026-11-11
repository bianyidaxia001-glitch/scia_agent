"""给学长看的演示包。

与 _打包给组员.py 的区别：
- 组员要改代码 → 带源码、分工书、看板、.env；
- 学长只要跑起来 → 带源码 + 预构建前端 + 数据库 + .env，
  **不带** _分工书 / docs 里与本项目无关的排期文档 / 组长的验证脚本。

只保留「能让系统跑起来」的必要内容，外加一份启动说明。
"""

from __future__ import annotations

import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "_交付"

# 只打包这些顶层条目（白名单，比黑名单安全）
INCLUDE_TOP = {
    "backend",
    "frontend",
    "data",
    "docs",
    "README.md",
    ".env.example",
    "start-demo.bat",
    "start-demo.ps1",
    "_学长演示说明.md",
    "_一键安装依赖.bat",
}

# 任意层级的缓存/产物目录
EXCLUDE_ANY_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".vitest_tmp",
    "node_modules",
    ".venv",
    "dist-server",
    "logs",
    "storage",          # 后端存储目录，演示库是 0 文件，带上也是空目录
}

EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".pyd", ".log", ".sqlite3-journal")
EXCLUDE_NAMES = {
    ".DS_Store",
    "Thumbs.db",
    "_mig_test.sqlite3",
    "_打包给组员.py",
    "_打包给学长.py",
    "_给组员的说明_先看我.md",
    "scia_demo.sqlite3.bak-before-0015",
}
EXCLUDE_PREFIXES = ("vitest.config.ts.timestamp-",)

# frontend/dist 要保留（学长不装 Node 也能跑），但去掉 sourcemap 省体积
EXCLUDE_SUFFIXES_DIST = (".map",)


# 不该给学长看的 docs 内部文档（排期、分工、交接、录音分析）
EXCLUDE_DOC_FILES = {
    "docs/重新分工与执行顺序.md",
    "docs/交接说明.md",
    "docs/剩余4天排期_重排.md",
    "docs/偏离评估_对照录音27.md",
    "docs/组员开工前待办.md",
    "docs/启动与运维手册.md",   # 组长自用运维手册，学长不需要
    "docs/老页面交接说明_QA与多智能体.md",
}


def rel_str(p: Path) -> str:
    return p.as_posix()


def collect() -> list[Path]:
    picked: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(ROOT)

        if not rel_dir.parts:
            dirnames[:] = [d for d in dirnames if d in INCLUDE_TOP]
        else:
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_ANY_DIRS]

        for fn in filenames:
            rel = (rel_dir / fn) if rel_dir.parts else Path(fn)

            if not rel.parts or rel.parts[0] not in INCLUDE_TOP:
                continue
            if fn in EXCLUDE_NAMES:
                continue
            if fn.endswith(EXCLUDE_SUFFIXES):
                continue
            if fn.startswith(EXCLUDE_PREFIXES):
                continue
            if rel_str(rel) in EXCLUDE_DOC_FILES:
                continue
            # dist 里的 sourcemap 不需要
            if "dist" in rel.parts and fn.endswith(EXCLUDE_SUFFIXES_DIST):
                continue

            picked.append(rel)

    return sorted(picked)


def main() -> int:
    dry = "--dry-run" in sys.argv
    files = collect()

    total = sum((ROOT / p).stat().st_size for p in files)

    by_top: dict[str, list[int]] = {}
    for p in files:
        top = p.parts[0] if len(p.parts) > 1 else "(根目录)"
        size = (ROOT / p).stat().st_size
        by_top.setdefault(top, [0, 0])
        by_top[top][0] += 1
        by_top[top][1] += size

    print(f"共 {len(files)} 个文件，{total / 1024 / 1024:.1f} MB\n")
    print(f"{'位置':<16}{'文件数':>8}{'体积':>12}")
    print("-" * 38)
    for top in sorted(by_top, key=lambda k: -by_top[k][1]):
        c, s = by_top[top]
        print(f"{top:<16}{c:>8}{s / 1024 / 1024:>11.1f}M")
    print("-" * 38)

    print("\n必要文件确认：")
    checks = {
        "_学长演示说明.md": "启动说明（第一眼看这个）",
        "_一键安装依赖.bat": "帮学长装 Python 依赖",
        "backend/app/main.py": "后端入口",
        "backend/requirements.txt": "运行依赖清单",
        "backend/.env": "环境配置（含大模型 Key）",
        "data/scia_demo.sqlite3": "演示数据库",
        "frontend/dist/index.html": "预构建前端",
        "start-demo.bat": "一键启动",
        "start-demo.ps1": "启动脚本",
    }
    missing = []
    for rel, desc in checks.items():
        ok = (ROOT / rel).is_file() and Path(rel) in files
        print(f"  {'✓' if ok else '✗'} {rel:<34}{desc}")
        if not ok:
            missing.append(rel)

    # 不该出现的东西
    print("\n不该打包的内容确认：")
    forbidden = {
        "_分工书": "内部分工材料，学长不需要",
        "_归档": "组长私人材料",
        "node_modules": "依赖目录",
        ".git": "版本历史",
        "docs/重新分工与执行顺序.md": "内部排期",
        "docs/交接说明.md": "内部交接",
        "docs/剩余4天排期_重排.md": "内部排期",
        "docs/偏离评估_对照录音27.md": "内部分析",
        "_给组员的说明_先看我.md": "组员的文档",
    }
    bad = []
    fset = {rel_str(p) for p in files}
    for k, why in forbidden.items():
        present = any(s == k or s.startswith(k + "/") for s in fset)
        print(f"  {'✗ 出现了' if present else '✓ 已排除'} {k:<32}{why}")
        if present:
            bad.append(k)

    if missing:
        print("\n[中止] 缺少必要文件。")
        return 1
    if bad:
        print("\n[中止] 有不该带的内容。")
        return 1

    if dry:
        print("\n--dry-run，未生成压缩包。")
        return 0

    OUT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%m%d-%H%M")
    out = OUT_DIR / f"科研辅助Agent_演示包_{stamp}.zip"

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            zf.write(ROOT / rel, arcname=Path("科研辅助Agent") / rel)

    size = out.stat().st_size
    print(f"\n已生成：{out}")
    print(f"压缩后 {size / 1024 / 1024:.1f} MB（原始 {total / 1024 / 1024:.1f} MB）")

    with zipfile.ZipFile(out) as zf:
        corrupt = zf.testzip()
        n = len(zf.namelist())
    if corrupt:
        print(f"[警告] 损坏：{corrupt}")
        return 1
    print(f"回读校验通过：{n} 个条目，无损坏")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
