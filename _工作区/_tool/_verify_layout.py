"""`_工作区` 目录自检（D4）。

## 为什么需要它

`_工作区/` 里 100+ 个脚本混放时，最典型的失效方式是**静默的**：

> 脚本把 `Path(__file__).resolve().parent.parent` 当仓库根。
> 把脚本从 `_工作区/` 移到 `_工作区/_tool/` 之后，它算出来的是 `_工作区/`，
> 于是 `ROOT / "data" / "scia_demo.sqlite3"` 变成不存在的路径。
>
> 它**不会报"路径算错了"**，而是报「演示库不存在」或更糟 ——
> 静默查了个空库，报告出「0 条数据」而你以为库里真没有。

D4 分区整理把 60+ 个脚本挪了位置，所以必须有一条机械判据。

## 三条判据

1. **分区完整**：`_tool/` 必须在；`_probe/` `_shots/` **存在才检查**（2026-12-12 清理后已删，
   见 `main()` 里的注释 —— 硬要求它们存在会让这条检查拦住整个 `check-all`）；
2. **工具能定位仓库根**：`_tool/` 里每个 `py` 跑一遍它的 ROOT 推导逻辑，
   结果必须是**含 `backend/` 与 `frontend/` 的那个目录**；
3. **没有残留旧层级**：`_tool/` 里不许再出现 `parent.parent` 硬编码。

## 不检查什么

不检查脚本能否真跑通 —— 它们大多要后端在跑、要有 token、要有特定数据。
那属于各脚本自己的验收，不是分区整理的范围。这里只保证「挪完位置，路径还对」。

用法：

    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_verify_layout.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

# `_工作区/` = 本文件（在 `_tool/` 下）的上两级。
# 这里**故意**用固定层级而不是"向上找仓库根"：本脚本要检查的正是
# "别的脚本能不能找对根"，它自己必须明确知道自己站在哪一层。
WS = Path(__file__).resolve().parent.parent
REPO = WS.parent
TOOL = WS / "_tool"
PROBE = WS / "_probe"
SHOTS = WS / "_shots"

#: 仓库根的判据：这两个目录同时存在。与各脚本里的 `next(...)` 推导保持一致。
def looks_like_repo(p: Path) -> bool:
    return (p / "backend").is_dir() and (p / "frontend").is_dir()


fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  ✓ " if ok else "  ✗ ") + name + (f"  —— {detail}" if detail and not ok else ""))
    if not ok:
        fails.append(f"{name} {detail}".strip())


def main() -> int:
    print("=" * 70)
    print("_工作区 分区自检")
    print("=" * 70)

    # ---- ① 分区目录
    #
    # 2026-12-12 改：原来要求 `_tool/` `_probe/` `_shots/` **三个都在**。
    # 12-12 大清理把 `_probe/`（77 个一次性脚本）与 `_shots/`（82 张诊断截图）
    # 整目录删了 —— 结论已落进 `design-v2.md`，脚本本身没有复用价值。
    # 于是这条检查从"守结构"变成"拦住整个 check-all"：
    # 它排在 probes 段第一位，一红就 `exit /b 1`，后面 11 个探针全不跑。
    #
    # 判据改成：**`_tool/` 必须在**（它是唯一还在的分区），
    # `_probe/` `_shots/` **存在才检查、不存在就明说跳过**。
    # 这样既不会因为"删了历史目录"误报，又在有人重建它们时继续守着。
    print("\n[1] 分区目录")
    check(f"_tool 可复用（{TOOL.name}/）存在", TOOL.is_dir())
    for d, label in ((PROBE, "_probe 一次性"), (SHOTS, "_shots 截图")):
        if d.is_dir():
            check(f"{label}（{d.name}/）存在", True)
        else:
            print(f"  -- 跳过 {label}（{d.name}/）：2026-12-12 清理后未重建")
    check("仓库根可识别", looks_like_repo(REPO), f"{REPO} 下没有 backend+frontend")

    # ---- ② 工具脚本能定位仓库根
    print("\n[2] _tool/ 里的脚本能否定位仓库根")
    py_files = sorted(TOOL.glob("*.py"))
    check("_tool 里有 py 脚本", len(py_files) > 0, f"只找到 {len(py_files)} 个")

    no_root: list[str] = []
    wrong_root: list[str] = []
    for p in py_files:
        src = p.read_text(encoding="utf-8")
        if "parents" not in src and "parent.parent" not in src:
            no_root.append(p.name)
            continue
        # 真跑一遍推导表达式，而不是看字符串像不像
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            wrong_root.append(f"{p.name}（语法错：{exc}）")
            continue
        found_root = None
        for node in ast.walk(tree):
            # ROOT = next(p for p in Path(__file__).resolve().parents if ...)
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "ROOT" for t in node.targets
            ):
                call = node.value
                if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "next":
                    # 用当前文件的真实路径求值
                    fake_file = p
                    scope = {"Path": Path, "__file__": str(fake_file)}
                    try:
                        expr = ast.unparse(call)
                        # 只放行纯 Path 运算，禁掉一切别的名字
                        for name in re.findall(r"\b([A-Za-z_]\w*)\b", expr):
                            if name in ("next", "p", "in", "if", "for", "is_dir", "and", "Path"):
                                continue
                            if name not in scope:
                                scope[name] = None
                        found_root = eval(expr, {"__builtins__": {"next": next}}, scope)
                    except Exception:
                        found_root = "EVAL_FAILED"
        if found_root is None:
            no_root.append(p.name)
        elif found_root == "EVAL_FAILED" or not isinstance(found_root, Path):
            wrong_root.append(f"{p.name}（推导求值失败）")
        elif not looks_like_repo(found_root):
            wrong_root.append(f"{p.name} → {found_root}")

    # **不要求每个脚本都推导仓库根**：纯 HTTP 的巡检（`_smoke_all_get.py`）
    # 与只用同目录资源的（`_verify_empty.py` 加载同目录 `_shot.py`）本来就不需要。
    # 硬要求它们写一个 `ROOT` 等于逼着加没用到的代码。
    # 真正要守的是：**凡写了推导的，结果必须对**。
    print(f"     （{len(py_files) - len(no_root)} 个写了推导，{len(no_root)} 个不需要）")
    check(
        "写了推导的结果都指向仓库根",
        not wrong_root,
        "这些算错了：" + "; ".join(wrong_root),
    )

    # ---- ③ 没有残留的硬编码层级
    print("\n[3] 残留的硬编码层级")
    # 排除本文件：它的注释和检查逻辑里必然出现 `parent.parent` 这个字面量
    me = Path(__file__).name
    leftovers = [
        p.name
        for p in py_files
        if p.name != me and "parent.parent" in p.read_text(encoding="utf-8")
    ]
    check(
        "_tool/ 里无 `parent.parent`",
        not leftovers,
        f"这些还在用固定层级：{leftovers}",
    )

    # ---- ④ 根目录只放目录，不放散落脚本
    print("\n[4] 根目录整洁度")
    stray = [
        p.name
        for p in WS.iterdir()
        if p.is_file() and p.suffix in (".py", ".mjs", ".png", ".jpg")
    ]
    check(
        "根目录没有散落的脚本/截图",
        not stray,
        f"还散着：{stray[:8]}",
    )

    # ---- ⑤ 同目录依赖不能断（D4 整理时踩过）
    print("\n[5] 同目录依赖")
    # `_walkthrough.mjs` 需要同目录的 `_probe-body.js`。整理时按后缀把后者
    # 归进了 `_probe/`，于是 `require_("./_probe-body.js")` 指向一个不存在的文件 ——
    # 而这类错误在**跑到那一行**之前完全看不出来。所以做成静态检查。
    broken: list[str] = []
    for p in sorted(TOOL.glob("*.mjs")) + sorted(TOOL.glob("*.js")):
        src = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'(?:from|require_?)\s*\(?\s*["\'](\./[^"\']+)["\']', src):
            target = (TOOL / m.group(1)[2:]).resolve()
            if not target.exists():
                broken.append(f"{p.name} → {m.group(1)}")
    for p in sorted(TOOL.glob("*.py")):
        src = p.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"^\s*from (_[a-z0-9_]+) import", src, re.M):
            mod = m.group(1)
            if mod == "__future__":
                continue
            if not (TOOL / f"{mod}.py").exists():
                broken.append(f"{p.name} → {mod}.py")
    check("_tool/ 内的同目录依赖不断链", not broken, "; ".join(broken[:6]))

    print()
    if fails:
        print(f"✗ {len(fails)} 项不通过：")
        for f in fails:
            print("   " + f)
        return 1
    print("✓ 分区自检通过：_tool 在 / 工具都能定位仓库根 / 无硬编码层级 / 根目录整洁")
    return 0


if __name__ == "__main__":
    sys.exit(main())
