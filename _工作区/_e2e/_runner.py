"""8 条主流程的走查 runner。一条命令跑完，输出「每条走通 / 卡在第几步 / 报什么错」。

## 用法

    # 全部跑（会真写库，跑完自动清理自己创建的东西）
    D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_e2e/_runner.py

    # 只跑某几条
    ... _runner.py --only f1 f2

    # 不动库，只看会做什么
    ... _runner.py --dry-run

    # 保留创建的数据（便于手动去页面看效果）
    ... _runner.py --keep

    # 输出 JSON（给 CI 或其他脚本吃）
    ... _runner.py --json _工作区/_e2e/report.json

## 为什么「跳过」不算失败

用户可能从库里已有文献直接开始，不一定每次从导入起步。
所以缺上游数据时流程标「跳过（缺 X）」而不是红。
但**如果上一条是走通的、这一条却缺数据，那才是真 bug** ——
runner 会把这种情况单独标成「断裂」，跟「跳过」区分开。

## 判定逻辑（这是这套东西的核心）

每步都问三件事，缺一个就不算走通：
1. **HTTP 通了？**（`ctx.api` 的 expect 全满足）
2. **返回里有东西？**（`check_not_empty`：不是 None / 空串 / 空列表）
3. **内容对得上？**（比如检索结果里真的包含刚导入的那篇）

第 3 条是重点。前两条只能证明"接口没报错"，
而项目历史上最严重的缺陷恰恰是**接口 200 但内容不对**
（"做了但接不上"四例：PDF 转 Word / 图表提取 / 导出材料包 404 / 阅读摘录只存 localStorage）。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from _common import (  # noqa: E402
    Ctx,
    Skipped,
    StepFailed,
    login,
    now_tag,
)


def load_flows(only: list[str] | None):
    files = sorted((HERE / "flows").glob("f*.py"))
    if only:
        files = [f for f in files if f.stem.split("_")[0] in only]
    out = []
    for f in files:
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        out.append(mod)
    return out


def run_one(mod, ctx: Ctx) -> dict:
    name = getattr(mod, "NAME", mod.__name__)
    needs = getattr(mod, "NEEDS", [])
    started = time.perf_counter()

    missing = [k for k in needs if not ctx.data.get(k)]
    if missing:
        return {
            "name": name,
            "status": "skipped",
            "reason": f"缺上游数据 {missing}",
            "ms": 0,
            "steps": [],
        }

    step_mark = len(ctx.steps)
    try:
        mod.run(ctx)
        return {
            "name": name,
            "status": "pass",
            "ms": round((time.perf_counter() - started) * 1000),
            "steps": ctx.steps[step_mark:],
        }
    except Skipped as exc:
        return {
            "name": name,
            "status": "skipped",
            "reason": str(exc),
            "ms": round((time.perf_counter() - started) * 1000),
            "steps": ctx.steps[step_mark:],
        }
    except StepFailed as exc:
        return {
            "name": name,
            "status": "fail",
            "step": exc.step,
            "reason": exc.reason,
            "detail": exc.detail,
            "ms": round((time.perf_counter() - started) * 1000),
            "steps": ctx.steps[step_mark:],
        }
    except Exception as exc:  # noqa: BLE001 - 脚本自身出错也要报，不能吞
        return {
            "name": name,
            "status": "error",
            "reason": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc()[-1500:],
            "ms": round((time.perf_counter() - started) * 1000),
            "steps": ctx.steps[step_mark:],
        }


def cleanup(ctx: Ctx) -> list[str]:
    """按创建的倒序删。**只删本次 remember 过的 id** —— 绝不做"清理测试数据"的模糊删除。"""
    notes: list[str] = []
    order = [
        ("ppt", None, None),
        ("review", "DELETE", "/reviews/{id}"),
        ("experiment_record", "DELETE", "/experiment-records/{id}"),
        ("topic_plan", None, None),          # 选题方案没有删除接口
        ("note", "DELETE", "/library/notes/{id}"),
        ("document", "DELETE", "/library/documents/{id}"),
    ]
    for kind, method, tmpl in order:
        ids = ctx.created.get(kind) or []
        for obj_id in reversed(ids):
            if not method or not tmpl:
                notes.append(f"{kind} {obj_id[:8]} 无删除接口，保留")
                continue
            try:
                ctx.api(method, tmpl.format(id=obj_id), expect=(200, 204), step=f"清理 {kind}")
                notes.append(f"{kind} {obj_id[:8]} 已删")
            except StepFailed as exc:
                notes.append(f"{kind} {obj_id[:8]} 删失败：{exc.reason}")
    return notes


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="+", help="只跑这些前缀，如 f1 f2")
    ap.add_argument("--dry-run", action="store_true", help="不登录、不动库")
    ap.add_argument("--keep", action="store_true", help="保留创建的数据")
    ap.add_argument("--json", dest="json_out", help="把报告写到这个路径")
    args = ap.parse_args(argv)

    flows = load_flows(args.only)
    if not flows:
        print("没找到任何流程文件")
        return 1

    ctx = Ctx(dry_run=args.dry_run, run_tag=now_tag())
    print("=" * 74)
    print(f"8 条主流程走查 —— {len(flows)} 条，标记 {ctx.run_tag}")
    print(f"模式：{'dry-run（不动库）' if args.dry_run else '真实执行'}")
    print("=" * 74)

    if not args.dry_run:
        try:
            login(ctx)
            print("登录成功\n")
        except StepFailed as exc:
            print(f"✗ 登录失败：{exc.reason}\n  后端在跑吗？curl http://127.0.0.1:8000/healthz")
            return 2

    results: list[dict] = []
    for mod in flows:
        if args.dry_run:
            print(f"  [dry-run] {getattr(mod, 'NAME', mod.__name__)}")
            continue
        r = run_one(mod, ctx)
        results.append(r)
        icon = {"pass": "✓", "fail": "✗", "skipped": "○", "error": "!"}[r["status"]]
        extra = ""
        if r["status"] == "fail":
            extra = f" — 卡在「{r['step']}」：{r['reason']}"
        elif r["status"] in ("skipped", "error"):
            extra = f" — {r.get('reason', '')[:90]}"
        print(f"  {icon} {r['name']}{extra}  ({r['ms']} ms)")

    if args.dry_run:
        print("\n（dry-run 结束）")
        return 0

    # ---- 断裂检测：上一条走通、这一条却缺数据
    broken = []
    prev_pass = False
    for r in results:
        if r["status"] == "skipped" and prev_pass:
            broken.append(r["name"])
        prev_pass = r["status"] == "pass"

    print("\n" + "-" * 74)
    passed = sum(1 for r in results if r["status"] == "pass")
    print(f"结果：{passed}/{len(results)} 走通")
    if broken:
        print(f"⚠ 疑似断裂（上游刚走通，下游却缺数据）：{broken}")
        print("  这不是「跳过」—— 说明上游声明产出了某个 id，下游取不到。")

    if not args.keep:
        print("\n清理本次创建的数据：")
        for line in cleanup(ctx):
            print(f"  {line}")
    else:
        print("\n--keep：保留本次数据。本次创建的 id：")
        print("  " + json.dumps(ctx.created, ensure_ascii=False, indent=2))

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {"run_tag": ctx.run_tag, "results": results,
                 "created": ctx.created, "broken": broken},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\n报告已写：{out}")

    # 退出码：有 fail / error 才是 1，跳过不算
    return 1 if any(r["status"] in ("fail", "error") for r in results) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
