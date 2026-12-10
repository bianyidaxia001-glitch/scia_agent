"""零回归 A/B 编排（B9-16）：真跑改造前代码，与改造后逐项比对。

## 为什么不能只比「186 / 439」这两个数

计划表 B9-16 的判据是**四件都要相同**：

1. 实体数
2. 关系数
3. 类型分布
4. Top10 实体

只比总数会放过两类静默错误：
- **类型错位**：实体数不变，但「铝合金」从 `material` 变成 `research_object`
  —— 图上看着一样，按类型筛选就少了一半。
- **合并/拆分**：实体数不变，但两个实体被合成一个、另一个被拆成两个 ——
  总数守恒，Top10 就变了。

所以真正要证明的是「**逐条相同**」：186 个 (类型, 名称) 完全一致、
439 条 (主体, 谓词, 客体) 完全一致，连 mention_count 都不许漂。

## 怎么拿到「改造前」的基准

`git show 2741a8b^:backend/app/services/domain/graph.py` —— 那是 B9-5 改分流之前的版本。

**用文件替换，不用 `sys.path` hack**：后者需要造 `legacy/app/__init__.py`，
Python 会把 `app` 当成命名空间包，真 `app.models` 就加载不到了（实测过，
不能只靠 `from __future__` 之类绕过）。

替换期间万一崩了会把旧文件留在工作区 —— 所以用 `try/finally` 保证恢复，
并在恢复后校验 sha 与备份一致。

## 为什么两个独立库副本

`build_graph` 整体重建（进来就删光未锁定的实体/关系）。用同一个副本跑两遍的话
第二遍是在第一遍结果上重建，一旦有差异就分不清是「代码差异」还是「脏数据」。

两边从同一份演示库复制，初始状态完全相同。

用法：
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_b9_zero_regression.py
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = Path("D:/WEIA/venvs/scia-backend/Scripts/python.exe")
DEMO_DB = ROOT / "data" / "scia_demo.sqlite3"
GRAPH = ROOT / "backend" / "app" / "services" / "domain" / "graph.py"
DUMP = ROOT / "_工作区" / "_b9_zr_dump.py"
REPORT = ROOT / "docs" / "B9_零回归比对.md"

#: B9-5（分流改查表）之前的提交。用它的父提交 = 未受 B9 影响的最后一版
BASELINE_COMMIT = "2741a8b^"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


#: 仓库内相对路径（`git show <rev>:<path>` 的 path 部分，正斜杠）
GRAPH_REL = "backend/app/services/domain/graph.py"


def git_show(spec: str, dest: Path) -> None:
    """`git show <rev>:<path>` 取文件内容。

    **必须带 `:path`** —— 只给 rev 时 `git show` 输出的是 commit 信息 + diff，
    写进 .py 会得到「Date: ... +0800」这种语法错误（第一版就这么错，
    报 `leading zeros in decimal integer literals`）。
    """
    out = subprocess.run(
        ["git", "show", f"{spec}:{GRAPH_REL}"],
        cwd=ROOT, capture_output=True, check=False,
    )
    if out.returncode != 0:
        raise SystemExit(
            f"git show {spec}:{GRAPH_REL} 失败："
            f"{out.stderr.decode('utf-8', 'replace')[:300]}"
        )
    # 兜底：拿到的内容必须像 Python 源码，否则宁可停（不能把垃圾写进仓库）
    head = out.stdout[:200].decode("utf-8", "replace")
    if not (head.lstrip().startswith(("\"\"\"", '"', "#", "from", "import"))):
        raise SystemExit(f"git show 返回的不是 Python 源码，开头是：{head[:120]!r}")
    dest.write_bytes(out.stdout)


def run_dump(db: Path, out: Path, label: str) -> dict:
    proc = subprocess.run(
        [str(PY), str(DUMP), "--db", str(db), "--out", str(out), "--label", label],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    print(proc.stdout.strip())
    if proc.returncode != 0:
        print(proc.stderr[-1500:], file=sys.stderr)
        raise SystemExit(f"[{label}] dump 失败")
    return json.loads(out.read_text(encoding="utf-8"))


def compare(before: dict, after: dict) -> dict:
    """逐条比对。返回结构与差异明细。"""
    diffs: list[str] = []

    # --- 1/2. 总数
    for key in ("entity_total", "relation_total"):
        b, a = before["build_stats"][key], after["build_stats"][key]
        if b != a:
            diffs.append(f"{key}: {b} → {a}")

    # --- 3. 类型分布 / 谓词分布
    for field in ("type_distribution", "predicate_distribution"):
        b, a = before[field], after[field]
        if b != a:
            keys = sorted(set(b) | set(a))
            for k in keys:
                if b.get(k) != a.get(k):
                    diffs.append(f"{field}[{k}]: {b.get(k)} → {a.get(k)}")

    # --- 4. Top10
    if before["top10_entities"] != after["top10_entities"]:
        diffs.append("top10_entities 不一致")
        for i, (b, a) in enumerate(
            zip(before["top10_entities"], after["top10_entities"]), 1
        ):
            if b != a:
                diffs.append(f"  第{i}名: {b} → {a}")

    # --- 逐实体（含 mention_count）
    b_map = {(e["type"], e["name"]): e for e in before["entities"]}
    a_map = {(e["type"], e["name"]): e for e in after["entities"]}
    only_before = sorted(set(b_map) - set(a_map))
    only_after = sorted(set(a_map) - set(b_map))
    for key in only_before:
        diffs.append(f"实体消失: {key[0]}/{key[1]}")
    for key in only_after:
        diffs.append(f"实体新增: {key[0]}/{key[1]}")
    for key in sorted(set(b_map) & set(a_map)):
        b, a = b_map[key], a_map[key]
        if b["mentions"] != a["mentions"] or b["documents"] != a["documents"]:
            diffs.append(
                f"计数变化 {key[0]}/{key[1]}: "
                f"mentions {b['mentions']}→{a['mentions']}, "
                f"documents {b['documents']}→{a['documents']}"
            )

    # --- 逐关系
    def rel_key(r: dict) -> tuple:
        return (r["subject"], r["predicate"], r["object"])

    b_rels = {rel_key(r): r for r in before["relations"]}
    a_rels = {rel_key(r): r for r in after["relations"]}
    for key in sorted(set(b_rels) - set(a_rels)):
        diffs.append(f"关系消失: {key[0]} -{key[1]}-> {key[2]}")
    for key in sorted(set(a_rels) - set(b_rels)):
        diffs.append(f"关系新增: {key[0]} -{key[1]}-> {key[2]}")
    for key in sorted(set(b_rels) & set(a_rels)):
        b, a = b_rels[key], a_rels[key]
        if b["support"] != a["support"] or b["confidence"] != a["confidence"]:
            diffs.append(
                f"关系属性变化 {key[0]} -{key[1]}-> {key[2]}: "
                f"support {b['support']}→{a['support']}, "
                f"confidence {b['confidence']}→{a['confidence']}"
            )

    return {
        "identical": not diffs,
        "diffs": diffs,
        "entities_before": len(before["entities"]),
        "entities_after": len(after["entities"]),
        "relations_before": len(before["relations"]),
        "relations_after": len(after["relations"]),
    }


def render_report(before: dict, after: dict, result: dict, ts: str) -> str:
    L = [
        "# B9-16 材料 / 金融零回归比对\n",
        f"> 生成于 {ts}。**这是实测结果，不是估算。**\n",
        "> 方法：`git show "
        f"{BASELINE_COMMIT}:backend/app/services/domain/graph.py` 覆盖当前文件跑一遍，"
        "恢复后再跑一遍，两边从**同一份演示库的两个副本**起跑。\n",
        "> 判据（计划表原文）：实体数、关系数、类型分布、Top10 实体**逐项相同**。\n",
        "\n## 一、结论\n",
    ]
    if result["identical"]:
        L.append("**✅ 零回归。四类判据逐项相同，连每个实体的提及次数、每条关系的支持数都没漂。**\n")
    else:
        L.append(f"**❌ 有 {len(result['diffs'])} 处差异**，逐条列在下面。\n")

    same_code = before.get("graph_sha256") == after.get("graph_sha256")
    L += [
        "\n## 二、两版代码指纹（自证不是 A/A 对比）\n",
        "「186→186 零回归」只有在**两边真的跑不同代码**时才有意义。"
        "否则同一个代码跑两遍必然相同，什么也没证明。\n",
        "| | 改造前 | 改造后 |",
        "|---|---|---|",
        f"| 来源 | `{BASELINE_COMMIT}` | `HEAD` |",
        f"| 字节数 | {before.get('graph_size')} | {after.get('graph_size')} |",
        f"| sha256 | `{(before.get('graph_sha256') or '')[:16]}…` | "
        f"`{(after.get('graph_sha256') or '')[:16]}…` |",
        "",
    ]
    if same_code:
        L.append("**❌ 两版代码指纹相同 —— 这次比对是 A/A，结论无效！**\n")
    else:
        L.append("**✅ 两版代码不同（sha256 不同），比对有效。**\n")

    L += [
        "\n## 三、总数\n",
        "| 指标 | 改造前 | 改造后 | 判定 |",
        "|---|---:|---:|---|",
    ]
    for key, label in (
        ("entity_total", "实体数"),
        ("relation_total", "关系数"),
        ("entities_created", "新建实体"),
        ("relations_created", "新建关系"),
        ("documents_processed", "处理文献"),
    ):
        b = before["build_stats"][key]
        a = after["build_stats"][key]
        mark = "✅" if b == a else f"❌ {b} → {a}"
        L.append(f"| {label} | {b} | {a} | {mark} |")

    L += ["\n## 四、类型分布（实体）\n", "| 类型 | 改造前 | 改造后 | 判定 |", "|---|---:|---:|---|"]
    for k in sorted(set(before["type_distribution"]) | set(after["type_distribution"])):
        b = before["type_distribution"].get(k, 0)
        a = after["type_distribution"].get(k, 0)
        L.append(f"| {k} | {b} | {a} | {'✅' if b == a else '❌'} |")

    L += ["\n## 五、谓词分布（关系）\n", "| 谓词 | 改造前 | 改造后 | 判定 |", "|---|---:|---:|---|"]
    for k in sorted(
        set(before["predicate_distribution"]) | set(after["predicate_distribution"])
    ):
        b = before["predicate_distribution"].get(k, 0)
        a = after["predicate_distribution"].get(k, 0)
        L.append(f"| {k} | {b} | {a} | {'✅' if b == a else '❌'} |")

    L += [
        "\n## 六、Top10 实体（按提及次数）\n",
        "| # | 改造前 | 改造后 | 判定 |",
        "|---:|---|---|---|",
    ]
    for i in range(max(len(before["top10_entities"]), len(after["top10_entities"]))):
        b = before["top10_entities"][i] if i < len(before["top10_entities"]) else None
        a = after["top10_entities"][i] if i < len(after["top10_entities"]) else None

        def fmt(x: dict | None) -> str:
            return "—" if x is None else f"{x['name']}（{x['type']}，{x['mentions']}）"

        L.append(f"| {i+1} | {fmt(b)} | {fmt(a)} | {'✅' if b == a else '❌'} |")

    L.append("\n## 七、逐条比对\n")
    L.append(
        f"- 改造前：{result['entities_before']} 实体 / {result['relations_before']} 关系\n"
        f"- 改造后：{result['entities_after']} 实体 / {result['relations_after']} 关系\n"
    )
    if result["identical"]:
        L.append(
            "- **每一个 (类型, 名称) 都相同，每一个 (主体, 谓词, 客体) 都相同，"
            "mention_count / support_count / confidence 全部相同。**\n"
        )
    else:
        L.append("\n差异明细：\n")
        for d in result["diffs"]:
            L.append(f"- {d}")
        L.append("")

    L += [
        "\n## 八、这份比对不能证明什么（诚实边界）\n",
        "1. **只覆盖材料 + 金融**。第三学科（generic）在改造前根本抽不出东西，"
        "没有「回归」可言 —— 那是新增能力，见 `docs/B9_抽取基线.md` §5.3。\n",
        "2. **不会发现「两套代码都错」的问题**。比对只能证明行为一致，"
        "不能证明行为正确。正确性靠 `data/samples/b9/` 那 36 篇的独立判据。\n",
        "3. **依赖演示库的当前内容**（199 篇）。换库要重跑，数字会不同。\n",
        "4. 演示库挂载的 21 个锁定实体、6 条锁定关系会参与重建，"
        "两边都走同样的保留逻辑 —— 这部分一致是**因为**两边代码都没碰锁定逻辑，"
        "不是因为它是重点。\n",
    ]
    # **必须逐元素换行**：原来写 `"".join(L)`，所有表格挤成一行 ——
    # Markdown 的表格/标题都靠换行分隔，join 不加 `\n` 就等于把整份报告
    # 渲成一坨（生成时看不出来，打开 md 才发现）。
    # 元素内部若已带 `\n`（多段），保留；只统一去掉尾部多余的。
    return "\n".join(line.rstrip("\n") for line in L)


def main() -> int:
    if not DEMO_DB.exists():
        raise SystemExit(f"演示库不存在：{DEMO_DB}")
    if not GRAPH.exists():
        raise SystemExit(f"graph.py 不存在：{GRAPH}")

    tmp = Path(tempfile.mkdtemp(prefix="b9zr-"))
    print(f"临时目录 {tmp}")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    graph_backup = tmp / "graph.py.new"
    shutil.copy2(GRAPH, graph_backup)
    new_sha = sha256(GRAPH)
    print(f"当前 graph.py sha256={new_sha[:16]}…（{len(GRAPH.read_bytes())} 字节）")

    db_a = tmp / "before.sqlite3"
    db_b = tmp / "after.sqlite3"
    shutil.copy2(DEMO_DB, db_a)
    shutil.copy2(DEMO_DB, db_b)

    try:
        # 阶段 1：换成改造前的 graph.py
        git_show(BASELINE_COMMIT, GRAPH)
        print(f"已换成 {BASELINE_COMMIT} 的 graph.py（{len(GRAPH.read_bytes())} 字节）")
        before = run_dump(db_a, tmp / "before.json", "改造前")
    finally:
        # **无论成败都恢复**，并校验字节一致 —— 让旧文件留在仓库里是最坏的结果
        shutil.copy2(graph_backup, GRAPH)
        restored = sha256(GRAPH)
        if restored != new_sha:
            print(f"❌ 恢复失败！期望 {new_sha[:16]}… 实得 {restored[:16]}…", file=sys.stderr)
            return 2
        print(f"已恢复 graph.py（sha 校验通过）")

    # 阶段 2：改造后
    after = run_dump(db_b, tmp / "after.json", "改造后")

    if before.get("graph_sha256") == after.get("graph_sha256"):
        # 到这一步说明替换没生效，比对是 A/A —— 必须硬失败，不能出一个假绿的报告
        raise SystemExit(
            "两版 graph.py 的 sha256 相同，说明文件替换没生效，本次比对无效"
        )

    result = compare(before, after)
    report = render_report(before, after, result, ts)
    REPORT.write_text(report, encoding="utf-8")

    print()
    print(f"实体 {before['build_stats']['entity_total']} → {after['build_stats']['entity_total']}")
    print(f"关系 {before['build_stats']['relation_total']} → {after['build_stats']['relation_total']}")
    if result["identical"]:
        print("✅ 零回归：逐条相同（含计数与置信度）")
    else:
        print(f"❌ {len(result['diffs'])} 处差异：")
        for d in result["diffs"][:15]:
            print("   " + d)
    print(f"\n报告已写 {REPORT}")
    print(f"临时目录（可删）：{tmp}")

    # 顺便把 git 里散落的临时库清掉
    for p in tmp.glob("*.sqlite3"):
        p.unlink()
    return 0 if result["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
