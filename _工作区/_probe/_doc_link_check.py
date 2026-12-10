"""文档交叉校验：① 内部 md 链接是否指向存在的文件 ② 关键数字是否全站一致。"""
from __future__ import annotations
import io, re, glob
from pathlib import Path

ROOT = Path(".").resolve()
files = ["AGENTS.md", "README.md", "交付说明.md", "体验指南.md",
         "服务器部署指南.md", "先看我.txt"] + sorted(glob.glob("docs/*.md"))

# ① 内部链接
print("=" * 72)
print("① 失效的内部链接")
print("=" * 72)
bad = 0
for f in files:
    p = ROOT / f
    if not p.exists():
        continue
    s = io.open(f, encoding="utf-8").read()
    base = p.parent
    for m in re.finditer(r"\[([^\]]{1,40})\]\(([^)]+)\)", s):
        target = m.group(2).strip()
        if target.startswith(("http", "#", "mailto:")):
            continue
        target = target.split("#")[0]
        if not target:
            continue
        cand = (base / target).resolve()
        if not cand.exists():
            cand2 = (ROOT / target).resolve()
            if not cand2.exists():
                line = s[: m.start()].count("\n") + 1
                print(f"  {f}:{line}  →  {m.group(2)}")
                bad += 1
print(f"  —— 共 {bad} 处\n")

# ② 关键数字一致性
print("=" * 72)
print("② 关键数字出现情况（人工看是否都指向同一值）")
print("=" * 72)
KEYS = {
    "后端测试条数": r"(?:pytest[^0-9]{0,10})?(\d{4})\s*(?:条|passed)",
    "前端测试条数": r"(\d{4})\s*(?:条|个)\s*(?:vitest|用例|/)\s*(?:\d{2,3})?\s*(?:文件)?",
    "迁移数": r"(\d{2})\s*(?:个|支)\s*迁移",
    "head": r"head\s*`?(00\d{2})`?",
    "路由数": r"(\d{3})\s*(?:条)?\s*(?:路径|路由)",
}
for label, pat in KEYS.items():
    vals: dict[str, list[str]] = {}
    for f in files:
        if not (ROOT / f).exists():
            continue
        s = io.open(f, encoding="utf-8").read()
        for i, l in enumerate(s.splitlines(), 1):
            for m in re.finditer(pat, l):
                v = m.group(1)
                vals.setdefault(v, []).append(f"{f}:{i}")
    if len(vals) > 1:
        print(f"\n  {label} —— 出现 {len(vals)} 种值：")
        for v, locs in sorted(vals.items(), key=lambda x: -len(x[1])):
            print(f"    {v:>6}  ×{len(locs):<3}  {', '.join(locs[:3])}{' …' if len(locs) > 3 else ''}")
    elif vals:
        print(f"  {label}: 全站统一为 {list(vals)[0]}（{len(list(vals.values())[0])} 处）")
