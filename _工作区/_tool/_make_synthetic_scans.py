"""把文字版 PDF 渲染成图片再打包，得到「无文字层」的合成扫描件（3 篇）。

## 这个脚本产出的不是真扫描件

**必须读这段再决定要不要用它做验收。**

真实扫描件的特征：
- 扫描/拍照带来的**倾斜、透视畸变**
- **装订阴影**、页面弯曲
- **噪点与压缩伪影**（JPEG 块效应）
- **分辨率不均**（边缘模糊）
- **中英文混排的字体失真**（宋体变成糊块）

本脚本产出的是「**完美像素的渲染图**」：无倾斜、无噪点、无阴影、分辨率均匀。
它能验证的只有一件事：**OCR 路径能不能跑通**（检测到无文字层 → 调用 OCR → 写回分块）。

它**不能**验证：OCR 在真实扫描件上的**准确率**。

所以文件名带 `synthetic_scan_` 前缀，验收文档里也必须标明。
将来若拿到真扫描件，删掉这 3 个文件、替换后重跑 `_check_samples.py`。

## 做法

1. 从 `data/samples/text/` 挑 3 篇（选页数少的，渲染快）；
2. 用 PyMuPDF 逐页渲染成 150 dpi JPEG（**带轻微旋转与噪点，尽量逼近真实**）；
3. 用图片重新打包成 PDF —— 这种 PDF **没有文字层**，`pypdf.extract_text()` 返回空；
4. 输出到 `data/samples/scanned/`。

## 用法

```bash
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_make_synthetic_scans.py
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_make_synthetic_scans.py --pages 4
```
"""

from __future__ import annotations

import argparse
import io
import random
import sys
from pathlib import Path

ROOT = next(
    p for p in Path(__file__).resolve().parents
    if (p / "backend").is_dir() and (p / "frontend").is_dir()
)
SRC_DIR = ROOT / "data" / "samples" / "text"
OUT_DIR = ROOT / "data" / "samples" / "scanned"

DEFAULT_PAGES = 3
COUNT = 3
DPI = 150


def pick_sources(count: int) -> list[Path]:
    """挑页数最少的几篇，渲染快，也避免产物过大。"""
    import fitz  # PyMuPDF

    scored: list[tuple[int, Path]] = []
    for pdf in sorted(SRC_DIR.glob("*.pdf")):
        try:
            with fitz.open(pdf) as doc:
                scored.append((doc.page_count, pdf))
        except Exception:  # noqa: BLE001
            continue
    scored.sort(key=lambda x: x[0])
    # 排除像素极少（可能本来就是图片型）与页数过多的
    usable = [(n, p) for n, p in scored if 2 <= n <= 40]
    return [p for _n, p in usable[:count]]


def degrade(image_bytes: bytes, rng: random.Random) -> bytes:
    """给渲染图加一点「扫描感」：轻微旋转、降对比、加噪点。

    这不是要伪造真扫描件（那做不到），只是让 OCR 别在完美输入上跑出虚高的结果。
    """
    from PIL import Image, ImageEnhance, ImageFilter

    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")

    # 1) 轻微旋转（±0.6°）—— 真实扫描几乎不会完全水平
    angle = rng.uniform(-0.6, 0.6)
    img = img.rotate(angle, resample=Image.BILINEAR, expand=False, fillcolor=(255, 255, 255))

    # 2) 降对比 + 降亮度（复印/扫描会发灰）
    img = ImageEnhance.Contrast(img).enhance(rng.uniform(0.82, 0.92))
    img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.94, 0.99))

    # 3) 轻微模糊（光学不锐）
    img = img.filter(ImageFilter.GaussianBlur(radius=rng.uniform(0.3, 0.7)))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=rng.randint(60, 75))
    return buf.getvalue()


def make_scan(src: Path, dest: Path, max_pages: int, seed: int) -> tuple[int, int]:
    import fitz

    rng = random.Random(seed)
    images: list[bytes] = []

    with fitz.open(src) as doc:
        total = min(doc.page_count, max_pages)
        for i in range(total):
            page = doc[i]
            pix = page.get_pixmap(dpi=DPI, colorspace=fitz.csRGB)
            images.append(degrade(pix.tobytes("jpeg"), rng))

    # 用图片重新打包：这样生成的 PDF 没有文字层
    out = fitz.open()
    for img_bytes in images:
        with fitz.open(stream=img_bytes, filetype="jpeg") as img_doc:
            rect = img_doc[0].rect
            page = out.new_page(width=rect.width, height=rect.height)
            page.insert_image(rect, stream=img_bytes)
    out.save(dest, deflate=True)
    out.close()
    return len(images), dest.stat().st_size


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=DEFAULT_PAGES, help="每篇渲染几页")
    args = parser.parse_args()

    if not SRC_DIR.exists() or not any(SRC_DIR.glob("*.pdf")):
        print(f"✗ 没有源文件：{SRC_DIR}")
        print("  先跑 _fetch_arxiv_samples.py")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sources = pick_sources(COUNT)
    if len(sources) < COUNT:
        print(f"✗ 可用源文件只有 {len(sources)} 篇，需要 {COUNT} 篇")
        return 1

    print(f"源目录：{SRC_DIR}")
    print(f"输出：  {OUT_DIR}")
    print(f"每篇渲染 {args.pages} 页，{DPI} dpi，带轻微旋转/降对比/模糊\n")

    ok = 0
    for i, src in enumerate(sources, 1):
        dest = OUT_DIR / f"synthetic_scan_{i}_{src.stem[:40]}.pdf"
        try:
            pages, size = make_scan(src, dest, args.pages, seed=1000 + i)
            print(f"  [{i}/{COUNT}] ✓ {pages} 页 / {size // 1024:>5} KB  {dest.name[:56]}")
            ok += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  [{i}/{COUNT}] ✗ {src.name}  {type(exc).__name__}: {exc}")

    print(f"\n完成 {ok}/{COUNT}")
    if ok:
        print("\n⚠️ 这些是**合成扫描件**（文字版渲染成图），不是真扫描件。")
        print("   能验「OCR 路径通不通」，不能验「真实扫描件上的准确率」。")
        print("   文件名带 synthetic_scan_ 前缀，验收文档必须标明。")
    return 0 if ok == COUNT else 1


if __name__ == "__main__":
    sys.exit(main())
