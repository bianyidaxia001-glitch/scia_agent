"""汇总探针输出，按「反馈是否可感知」重新分类。

- HOVER-WEAK 里，文字色同时变化（对比度提升 ≥ 20%）→ 记为 weak-visible（能感知）
- 文字色不变、只有背景微弱变化 → 记为 weak-blind（看不见）
"""
import io, re, glob, os

files = sorted(glob.glob("_工作区/_UI细节排查/v3*.txt"))
rows = {}
cur = None
pending = None

for f in files:
    for line in io.open(f, encoding="utf-8", errors="replace"):
        m = re.match(r"===== (\S+)\s+(\d+) 元素 / (\d+) 命中", line)
        if m:
            cur = m.group(1)
            rows.setdefault(cur, {"total": int(m.group(2)), "hit": int(m.group(3)),
                                  "none": 0, "weak_blind": 0, "weak_visible": 0,
                                  "state": 0, "unreadable": 0, "items": []})
            pending = None
            continue
        if line.startswith("[") and cur:
            pending = line.strip()
            if "HOVER-NONE" in line:
                rows[cur]["none"] += 1
            if "STATE-" in line:
                rows[cur]["state"] += 1
            if "HOVER-UNREADABLE" in line:
                rows[cur]["unreadable"] += 1
            continue
        if pending and line.strip().startswith("bg "):
            if "HOVER-WEAK" in pending:
                if "| fg = |" in line:
                    rows[cur]["weak_blind"] += 1
                    rows[cur]["items"].append(("weak_blind", pending))
                else:
                    rows[cur]["weak_visible"] += 1
            pending = None

print(f"{'页面':<12}{'元素':>5}{'命中':>5}{'无反馈':>7}{'弱且看不见':>11}{'弱但可见':>9}{'选中被改':>9}")
print("-" * 62)
T = {"total": 0, "hit": 0, "none": 0, "weak_blind": 0, "weak_visible": 0, "state": 0, "unreadable": 0}
for p, r in rows.items():
    print(f"{p:<12}{r['total']:>5}{r['hit']:>5}{r['none']:>7}{r['weak_blind']:>11}{r['weak_visible']:>9}{r['state']:>9}")
    for k in T:
        T[k] += r[k]
print("-" * 62)
print(f"{'合计':<12}{T['total']:>5}{T['hit']:>5}{T['none']:>7}{T['weak_blind']:>11}{T['weak_visible']:>9}{T['state']:>9}")

print("\n\n===== 「弱且看不见」的元素清单 =====")
for p, r in rows.items():
    for kind, txt in r["items"]:
        print(f"{p:<12} {txt[:96]}")
