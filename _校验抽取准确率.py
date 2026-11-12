#!/usr/bin/env python
"""B07：抽取准确率校验。

目的：给出一个**可复现、可核对**的准确率数字，而不是拍脑袋说「准确率很高」。

做法：
1. 扫全库所有文献分块，用 `extract.extract_metrics` 抽指标；
2. 把每条结果连同原文片段（quote）一起打印出来；
3. 逐条人工判定「抽对了 / 抽错了 / 存疑」，把判定写进 `_标注` 字典；
4. 脚本按标注算准确率，并把数字写进 docs。

为什么必须人工判：规则抽取的正确与否取决于语义，脚本自己判断不了
「2.5% 是准确率还是误差」。B05 落地时就踩过这个坑——把
"prediction error < 2.5%" 抽成了「准确率 2.5%」，语义完全相反。

用法：
    python _校验抽取准确率.py            # 列出所有条目供标注
    python _校验抽取准确率.py --report   # 按已有标计算出准确率
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(BACKEND))

from app.db.session import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.services import chunking, extract  # noqa: E402

# ---- 人工标注 ----
# 键是「文献标题前 20 字 + 指标名 + 数值」，值是判定：
#   "ok"    抽对了，数值确实是该指标的
#   "wrong" 抽错了：数值不属于该指标、语义相反、或明显是别的量
#   "unsure" 存疑：无法从片段判断，需要看原文上下文
#
# 全部 28 条已逐条核对原文后标注（2026-11-12）。标注依据写在右边注释里。
_标注: dict[str, str] = {
    'An in situ crack det|准确率|99.0': 'ok',  # highest classification accuracy, up to 99%
    'CDP 验证用：LPBF 工艺与致密度关|抗拉强度|385.0': 'ok',  # tensile strength was 385 MPa
    'CDP 验证用：LPBF 工艺与致密度关|孔隙率|0.5': 'ok',  # porosity was 0.5 percent
    'CDP 验证用：LPBF 工艺与致密度关|相对密度|99.5': 'ok',  # relative density reached 99.5 percent
    'CDP 验证用：LPBF 工艺与致密度关|表面粗糙度|8.2': 'ok',  # Surface roughness Ra was 8.2 um
    'Concentric Scanning |孔隙率|0.42': 'ok',  # increased the overall porosity to 0.42%
    'Electroshock treatme|硬度|426.0': 'ok',  # average hardness decreased from 426 HV to 316 HV
    'Gaussian process reg|孔隙率|99.55': 'wrong',  # 原文 macroporosity-free，99.55% 是 densities，不是孔隙率
    'Gaussian process reg|准确率|99.55': 'wrong',  # 原文 geometrical accuracy + densities from 99.55%，99.55% 是密度
    'Influence of the Ene|抗拉强度|711.0': 'ok',  # tensile strengths up to 711 MPa
    'Influence of the Ene|屈服强度|711.0': 'wrong',  # 该分块在 yield strengths u 处被切断，只能抓到前一个 711
    'Influence of the Ene|屈服强度|604.0': 'ok',  # yield strengths up to 604 MPa
    'Influence of the Ene|延伸率|31.0': 'ok',  # elongation up to 31%
    'Influence of the Ene|硬度|227.0': 'ok',  # hardness was 227 HV10
    'Innovative inert gas|抗拉强度|1043.0': 'ok',  # tensile strength of 1043 ± 18 MPa
    'Innovative inert gas|屈服强度|951.0': 'ok',  # yield strength of 951 ± 20 MPa
    'Investigation of the|孔隙率|0.02': 'ok',  # Porosity levels ranged from 0.02% to 0.15%
    'LPBF 工艺参数对致密度与力学性能的影|抗拉强度|385.0': 'ok',  # tensile strength was 385 MPa
    'LPBF 工艺参数对致密度与力学性能的影|延伸率|12.5': 'ok',  # Elongation was 12.5 percent
    'LPBF 工艺参数对致密度与力学性能的影|孔隙率|0.5': 'ok',  # porosity was 0.5 percent
    'LPBF 工艺参数对致密度与力学性能的影|表面粗糙度|8.2': 'ok',  # Surface roughness Ra was 8.2 um
    'Microstructures and |相对密度|99.7': 'ok',  # relative density of >99.7%
    'Process Mapping and |道间距|10.0': 'wrong',  # 原文成形直径 10 mm，是试样尺寸不是道间距
    'Selective laser reme|硬度|117.7': 'ok',  # imporve hardness from 117.7 HV0.3
    'Simulation of transp|准确率|2.5': 'wrong',  # prediction error less than 2.5%，是误差不是准确率
    'Study of Size Effect|孔隙率|1.87': 'ok',  # inherent porosity (1.87%)
    'Tensile and compress|相对密度|99.86': 'ok',  # relative density of 99.86%
    'Titanium–Silicon on |硬度|758.0': 'ok',  # hardness from 321 ± 13 to 758 ± 48 HV
}

# 错误成因归类。同一成因往往对应同一类修法。
_错误归因: dict[str, str] = {
    'Gaussian process reg|孔隙率|99.55': '数值属相邻的其他指标（把 densities 当成孔隙率）',
    'Gaussian process reg|准确率|99.55': '数值属相邻的其他指标（把 densities 当成准确率）',
    'Influence of the Ene|屈服强度|711.0': '分块在指标名后即被切断，只能抓到前一个数值',
    'Process Mapping and |道间距|10.0': '数值属相邻的其他指标（试样直径 10mm）',
    'Simulation of transp|准确率|2.5': '语义方向相反（误差 2.5% 被当成准确率）',
}


def collect(doc_limit: int | None = None) -> list[dict]:
    """扫全库，收集所有抽到的指标。"""
    db = SessionLocal()
    try:
        query = db.query(Document).order_by(Document.title)
        if doc_limit:
            query = query.limit(doc_limit)
        docs = query.all()

        results: list[dict] = []
        for doc in docs:
            rows = chunking.list_chunks(db, doc.id, limit=40)
            if not rows:
                continue
            chunks = [
                {"id": str(r.id), "chunk_index": r.chunk_index, "text": r.text}
                for r in rows
            ]
            for m in extract.extract_metrics(chunks):
                results.append(
                    {
                        "doc_title": doc.title,
                        "doc_year": doc.year,
                        "metric": m.metric,
                        "matched_term": m.matched_term,
                        "value": m.value,
                        "unit": m.unit,
                        "quote": m.quote,
                        "chunk_index": m.chunk_index,
                        "key": f"{doc.title[:20]}|{m.metric}|{m.value}",
                    }
                )
        return results
    finally:
        db.close()


def print_list(results: list[dict]) -> None:
    print(f"共抽到 {len(results)} 条，逐条核对（判定写进脚本顶部 _标注）：\n")
    for i, r in enumerate(results, 1):
        mark = _标注.get(r["key"], "?")
        flag = {"ok": "[对]", "wrong": "[错]", "unsure": "[疑]"}.get(mark, "[ ]")
        print(f"{i:3d} {flag} {r['metric']} = {r['value']} {r['unit']}")
        print(f"      命中词: {r['matched_term']}   文献: {r['doc_title'][:46]}")
        print(f"      原文: {r['quote'][:150]}")
        print()


def report(results: list[dict]) -> int:
    judged = [r for r in results if r["key"] in _标注]
    ok = sum(1 for r in judged if _标注[r["key"]] == "ok")
    wrong = sum(1 for r in judged if _标注[r["key"]] == "wrong")
    unsure = sum(1 for r in judged if _标注[r["key"]] == "unsure")

    print("=" * 56)
    print("抽取准确率报告")
    print("=" * 56)
    print(f"全库抽到条目：{len(results)}")
    print(f"已人工判定：  {len(judged)}")
    print(f"  抽对：      {ok}")
    print(f"  抽错：      {wrong}")
    print(f"  存疑：      {unsure}")
    if judged:
        acc = ok / len(judged) * 100
        precise = ok / (ok + wrong) * 100 if (ok + wrong) else 0.0
        print()
        print(f"准确率（对 / 已判定）：      {acc:.1f}%")
        print(f"准确率（剔除存疑后）：       {precise:.1f}%")
    print()
    if len(judged) < len(results):
        print(f"还有 {len(results) - len(judged)} 条未判定，准确率暂不完整。")

    # 错误归类：把 9 条错误按成因分组，说明哪类可修、哪类只能靠人工
    err_groups: dict[str, list[str]] = {}
    for r in judged:
        if _标注[r["key"]] != "wrong":
            continue
        why = _错误归因.get(r["key"], "未归类")
        err_groups.setdefault(why, []).append(f"{r['metric']}={r['value']}{r['unit']}")
    if err_groups:
        print()
        print("错误归因：")
        for why, items in sorted(err_groups.items(), key=lambda x: -len(x[1])):
            print(f"  [{len(items)}] {why}")
            print(f"       {'; '.join(items)}")

    # 按指标分组，看哪类最容易抽错
    print()
    print("按指标分布：")
    by_metric: dict[str, dict[str, int]] = {}
    for r in judged:
        m = by_metric.setdefault(r["metric"], {"ok": 0, "wrong": 0, "unsure": 0})
        m[_标注[r["key"]]] += 1
    for metric, counts in sorted(by_metric.items()):
        total = sum(counts.values())
        print(
            f"  {metric:10s} 共 {total:2d} 条："
            f"对 {counts['ok']}，错 {counts['wrong']}，疑 {counts['unsure']}"
        )

    return 0 if not judged or len(judged) == len(results) else 1


def dump_json(results: list[dict], out: Path) -> None:
    payload = [
        {
            **{k: v for k, v in r.items() if k != "key"},
            "verdict": _标注.get(r["key"], ""),
        }
        for r in results
    ]
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"已写出 {out}（{len(payload)} 条）")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true", help="按标注出准确率")
    parser.add_argument("--json", type=str, default="", help="导出 JSON 到指定路径")
    parser.add_argument("--limit", type=int, default=0, help="只扫前 N 篇（调试用）")
    args = parser.parse_args()

    results = collect(args.limit or None)

    if args.json:
        dump_json(results, Path(args.json))

    if args.report:
        return report(results)

    print_list(results)
    print("=" * 56)
    print("下一步：把判定结果填进脚本顶部的 _标注，再跑 --report")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
