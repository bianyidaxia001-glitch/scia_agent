"""生成 B3-13 验收用的 PDF：300 页（判据「300 页打开 ≤3s」）。

## 为什么自己造而不是用 data/samples

`data/samples` 里最长的一篇 13 页。300 页的样本必须自己造 —— 但这个样本只能验
「渲染调度 / 虚拟滚动 / 打开耗时」，**不能**验真实论文的字体与图表复杂度。
报告里要写清这个区别。
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

OUT = Path(__file__).parent


def main() -> None:
    pages = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    stamp = sys.argv[2] if len(sys.argv) > 2 else "0000"
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for page_no in range(1, pages + 1):
        page = writer.add_blank_page(width=595, height=842)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        lines = [f"B313 perf sample {stamp} - page {page_no} of {pages}"]
        lines += [
            f"Line {i}: laser powder bed fusion process window characterisation."
            for i in range(1, 26)
        ]
        parts = []
        y = 800
        for line in lines:
            escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
            parts.append(f"BT /F1 10 Tf 48 {y} Td ({escaped}) Tj ET")
            y -= 28
        stream = DecodedStreamObject()
        stream.set_data("\n".join(parts).encode("latin-1", "replace"))
        page[NameObject("/Contents")] = writer._add_object(stream)

    buffer = io.BytesIO()
    writer.write(buffer)
    path = OUT / f"perf-{pages}-{stamp}.pdf"
    path.write_bytes(buffer.getvalue())
    print(path.name, len(buffer.getvalue()), "bytes")


if __name__ == "__main__":
    main()
