"""文档过时点扫描 v2：路径按文件名全仓索引，避免 v1 的假阳性。"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(".").resolve()
SKIP = {"node_modules", ".git", ".workbuddy", "__pycache__", "coverage", "dist", "dist-server"}

# 全仓文件名索引（只建一次）
INDEX: dict[str, int] = defaultdict(int)
for p in ROOT.rglob("*"):
    if any(s in p.parts for s in SKIP):
        continue
    if p.is_file():
        INDEX[p.name] += 1

DELETED_DOCS = ["产品诊断与重做方案", "创新与增强清单_20261127", "项目体检报告_20261127",
                "抽取准确率校验", "UI皮肤_描边细线", "走查报告_D皮肤", "界面体检报告_20261207"]
DELETED_DIRS = ["_uiold", "UI皮肤探索", "_截图_v2存档", "dist-server", "_交付/"]
HISTORY = ("已删", "git 历史", "git show", "~~", "历史可查", "原文件", "早于", "当时")

files = [ROOT / n for n in ("AGENTS.md", "README.md", "交付说明.md", "体验指南.md",
                            "服务器部署指南.md", "先看我.txt")]
files += sorted((ROOT / "docs").glob("*.md"))

dead = defaultdict(list)
del_refs = defaultdict(list)
del_dirs = defaultdict(list)

for f in files:
    if not f.exists():
        continue
    text = f.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()
    rel = str(f.relative_to(ROOT)).replace("\\", "/")

    for m in re.finditer(r"`([A-Za-z_][\w./\-]*\.(?:md|py|ts|vue|mjs|bat|ps1|json|css|sqlite3))`", text):
        p = m.group(1)
        base = p.split("/")[-1]
        if INDEX.get(base, 0) > 0:
            continue
        ln = text[: m.start()].count("\n") + 1
        line = lines[ln - 1] if ln <= len(lines) else ""
        if not any(h in line for h in HISTORY):
            dead[rel].append((ln, p, line.strip()[:80]))

    for i, l in enumerate(lines, 1):
        if any(h in l for h in HISTORY):
            continue
        for d in DELETED_DOCS:
            if d in l:
                del_refs[rel].append((i, d, l.strip()[:90]))
        for d in DELETED_DIRS:
            if d in l:
                del_dirs[rel].append((i, d, l.strip()[:90]))

for title, data in (("失效路径（全仓找不到该文件名）", dead),
                    ("已删文档引用", del_refs),
                    ("已删目录引用", del_dirs)):
    print("=" * 72)
    print(title)
    print("=" * 72)
    for f, items in sorted(data.items()):
        for it in items:
            print(f"  {f}:{it[0]}  {it[1]}   {it[2] if len(it) > 2 else ''}")
    print(f"  —— 共 {sum(len(v) for v in data.values())} 处\n")
