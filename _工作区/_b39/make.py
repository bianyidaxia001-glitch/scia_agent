"""生成 B3-9 验收用的两份 PDF（内容带随机后缀，保证每轮字节都不同）。

为什么要带后缀：验收要验的是「判重命中的是**这一轮**刚导的那条元数据」。
若两份 PDF 字节固定，第二轮上传时 `file_sha256` 会命中上一轮留下的那条文献
（它已经有原文了），于是走「已有原文 → 删文件」分支，看起来像功能坏了。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

OUT = Path(__file__).parent

BODY = (
    "Laser powder bed fusion of Ti-6Al-4V was investigated in this study. "
    "Increasing the scan speed from 800 mm/s to 1200 mm/s reduced the relative density "
    "from 99.5 percent to 98.1 percent and promoted balling defects on the top surface. "
    "Porosity measured by Archimedes method increased from 0.5 percent to 1.9 percent. "
    "A volumetric energy density of 55 J per cubic millimetre produced fully dense samples."
)


def make(path: Path, *, title: str, doi: str, body: str) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    lines = [
        title,
        "School of Materials Science, Inner Mongolia University of Technology",
        f"https://doi.org/{doi}",
    ]
    for index in range(0, len(body), 90):
        lines.append(body[index : index + 90])

    parts = []
    y = 790
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        parts.append(f"BT /F1 10 Tf 60 {y} Td ({escaped}) Tj ET")
        y -= 15
    stream = DecodedStreamObject()
    stream.set_data("\n".join(parts).encode("latin-1", "replace"))
    page[NameObject("/Contents")] = writer._add_object(stream)

    buffer = io.BytesIO()
    writer.write(buffer)
    path.write_bytes(buffer.getvalue())
    print(f"{path.name} {len(buffer.getvalue())} bytes")


def main() -> None:
    stamp = sys.argv[1] if len(sys.argv) > 1 else "00000"
    title = f"Laser powder bed fusion of Ti-6Al-4V: process optimisation {stamp}"
    make(OUT / f"paper-{stamp}.pdf", title=title, doi=f"10.1016/j.addma.2026.{stamp}01", body=BODY)
    # 只有标题行、没有正文 → 抽得到标题（能判重）但全文 < 200 字（视为无文本层）
    make(OUT / f"scan-{stamp}.pdf", title=title, doi=f"10.1016/j.addma.2026.{stamp}02", body="")


if __name__ == "__main__":
    main()
