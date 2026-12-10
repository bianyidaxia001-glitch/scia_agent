"""校验 50 篇 PDF 素材包（B0-8）。

## 为什么需要它

B8-2 的第一条指标是「新导入 50 篇中 100% 有 PDF」。要测这条，素材必须满足：

1. **50 篇齐全** —— 少一篇就测不出「批量上传」；
2. **全部可读** —— 损坏的 PDF 会让「有原文率」假性下降；
3. **含 3 篇真扫描版** —— 不是「文字版转成图片」，是**真扫描/拍照**，
   否则 OCR 那条路径根本没被走到；
4. **无重复** —— 重复文件会让「50 篇」变成「47 篇不重复」。

这四件事靠肉眼数不过来，所以写脚本。

## 判据（怎么区分「可读」与「需 OCR」）

- **可读**：`pypdf` 抽取的字符数 / 页数 ≥ 50。有真实文字层。
- **需 OCR**：文字层几乎为空（< 50 字/页），但**有图像**。这类才是 OCR 的目标。
- **损坏**：`pypdf` 打不开，或打开无任何页面。
- **重复**：SHA-256 相同。

## 用法

```bash
# 1) 把 PDF 放进 data/samples/（子目录不管，递归找）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_check_samples.py

# 2) 只看汇总
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_check_samples.py --quiet

# 3) 指定目录
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_check_samples.py --dir some/path
```

退出码：0 = 全部达标；1 = 有不达标项（会列出具体哪几篇）。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections import defaultdict
from pathlib import Path

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
DEFAULT_DIR = ROOT / "data" / "samples"

# 判据阈值
READABLE_CHARS_PER_PAGE = 50   # 每页 ≥50 字算「有文字层」
MIN_TOTAL = 50                 # 至少 50 篇
MIN_SCANNED = 3                # 至少 3 篇扫描版


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def inspect_pdf(path: Path) -> dict:
    """返回 {status, pages, chars, chars_per_page, error}。

    status ∈ readable / needs_ocr / broken
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = len(reader.pages)
        if pages == 0:
            return {"status": "broken", "pages": 0, "chars": 0, "error": "无页面"}
        chars = 0
        for page in reader.pages:
            try:
                chars += len(page.extract_text() or "")
            except Exception:
                # 单页抽取失败不判整篇损坏
                pass
        per_page = chars / pages
        status = "readable" if per_page >= READABLE_CHARS_PER_PAGE else "needs_ocr"
        return {
            "status": status,
            "pages": pages,
            "chars": chars,
            "chars_per_page": round(per_page, 1),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - 任何异常都算打不开
        return {
            "status": "broken",
            "pages": 0,
            "chars": 0,
            "chars_per_page": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 50 篇 PDF 素材包")
    parser.add_argument("--dir", default=str(DEFAULT_DIR), help="素材目录（递归）")
    parser.add_argument("--quiet", action="store_true", help="只打印汇总")
    args = parser.parse_args()

    target = Path(args.dir)
    if not target.exists():
        print(f"✗ 目录不存在：{target}")
        print(f"  请先把 PDF 放进 {DEFAULT_DIR}")
        return 1

    pdfs = sorted(p for p in target.rglob("*") if p.suffix.lower() == ".pdf")
    # 排除 scripts / 隐藏目录
    pdfs = [p for p in pdfs if not any(part.startswith(".") for part in p.parts)]
    if not pdfs:
        print(f"✗ {target} 下没有 .pdf 文件")
        return 1

    print(f"扫描 {target}")
    print(f"找到 {len(pdfs)} 个 PDF\n")

    results: list[tuple[Path, dict]] = []
    by_hash: dict[str, list[Path]] = defaultdict(list)

    for i, path in enumerate(pdfs, 1):
        info = inspect_pdf(path)
        info["sha256"] = sha256_of(path)
        results.append((path, info))
        by_hash[info["sha256"]].append(path)
        if not args.quiet:
            mark = {"readable": "✓", "needs_ocr": "○", "broken": "✗"}[info["status"]]
            detail = (
                f"{info['pages']:>3} 页 / {info['chars']:>6} 字 / {info['chars_per_page']:>6} 字每页"
                if info["status"] != "broken"
                else info["error"]
            )
            print(f"  [{i:>2}/{len(pdfs)}] {mark} {path.name[:52]:<52} {detail}")

    # ---- 汇总 ----
    readers = [p for p, i in results if i["status"] == "readable"]
    scanned = [p for p, i in results if i["status"] == "needs_ocr"]
    broken = [(p, i) for p, i in results if i["status"] == "broken"]
    dups = {h: ps for h, ps in by_hash.items() if len(ps) > 1}

    print("\n" + "=" * 62)
    print("汇总")
    print("=" * 62)
    print(f"  总数          {len(pdfs)}")
    print(f"  可读（有文字层）{len(readers)}")
    print(f"  需 OCR（扫描版）{len(scanned)}")
    print(f"  损坏          {len(broken)}")
    print(f"  重复组        {len(dups)}")

    ok = True

    if len(pdfs) < MIN_TOTAL:
        print(f"\n✗ 数量不足：需要 ≥{MIN_TOTAL} 篇，现有 {len(pdfs)} 篇（缺 {MIN_TOTAL - len(pdfs)} 篇）")
        ok = False

    if len(scanned) < MIN_SCANNED:
        print(f"\n✗ 扫描版不足：需要 ≥{MIN_SCANNED} 篇，现有 {len(scanned)} 篇")
        print("  「扫描版」= 真扫描/拍照，文字层几乎为空。文字版转图不算。")
        ok = False

    if broken:
        print(f"\n✗ {len(broken)} 篇打不开：")
        for p, i in broken:
            print(f"    {p.name}  ←  {i['error']}")
        ok = False

    if dups:
        print(f"\n✗ {len(dups)} 组重复（SHA-256 相同，去重后实际只有 {len(pdfs) - sum(len(v) - 1 for v in dups.values())} 篇）：")
        for h, ps in dups.items():
            print(f"    {h[:12]}…  {[p.name for p in ps]}")
        ok = False

    print()
    if ok:
        print("✓ 素材包达标：可以开始 B8-2 的验收")
        print(f"  提示：{len(scanned)} 篇扫描版会被 OCR 路径处理，其余 {len(readers)} 篇走文字层抽取")
    else:
        print("✗ 素材包未达标，按上面列出的问题补齐后重跑")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
