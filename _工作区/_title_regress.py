"""标题抽取全库回归：对 storage 下所有 PDF（+ 那篇金融论文）跑抽取，落盘对比。

用法：
    python _title_regress.py before   # 改之前跑，存基线
    python _title_regress.py after    # 改之后跑，和基线逐篇比对
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.metadata.pdf import analyse_pdf_text, extract_pdf_text  # noqa: E402

OUT = Path(__file__).resolve().parent / "_title_baseline.json"

EXTRA = [ROOT / "个人材料" / "金融市场一体化对企业合规发展的影响研究_沈伟鹏.pdf"]


def collect() -> dict[str, dict]:
    paths = sorted((ROOT / "backend" / "storage" / "documents").rglob("*.pdf"))
    paths += [p for p in EXTRA if p.exists()]
    result: dict[str, dict] = {}
    for path in paths:
        try:
            text = extract_pdf_text(path, max_pages=2)
            meta = analyse_pdf_text(text)
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            result[path.name] = {
                "title": meta.title,
                "year": meta.year,
                "confidence": meta.confidence,
                "first20": lines[:20],
            }
        except Exception as exc:  # noqa: BLE001 - 回归脚本要记下失败而不是中断
            result[path.name] = {"error": str(exc)}
    return result


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "after"
    data = collect()

    if mode == "before":
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"基线已写入 {OUT.name}：{len(data)} 篇")
        for name, row in data.items():
            print(f"  {name[:44]:46s} {str(row.get('title'))[:52]}")
        return 0

    base = json.loads(OUT.read_text(encoding="utf-8"))
    same = changed = worse = 0
    for name, row in data.items():
        old = base.get(name, {})
        old_title, new_title = old.get("title"), row.get("title")
        if old_title == new_title:
            same += 1
            continue
        changed += 1
        print(f"\n[变化] {name}")
        print(f"   旧: {old_title}")
        print(f"   新: {new_title}")
        if row.get("first20"):
            print("   前 20 行:")
            for i, line in enumerate(row["first20"]):
                print(f"     {i:2d} | {line[:76]}")
    print(f"\n合计 {len(data)} 篇：未变 {same} / 变化 {changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
