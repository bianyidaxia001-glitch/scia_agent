"""生成 B3-10 验收用的 PDF：正文里带唯一标记（重复 3 次、跨多个分块）。

用法：`python _工作区/_b310/make_pdf.py <stamp>`
然后 `node _工作区/_布局重做/_verify-b3-10.mjs <token> <stamp>`。

## 为什么标记要出现 3 次

「正文命中」最容易做错的地方是**一篇文献因为多处命中而出现多行**。
只出现 1 次的样本验不出这一点：无论用 EXISTS 还是 JOIN，结果都是 1 行。
出现 3 次、且分散在多个分块里时，JOIN 会返回多行、`total` 也翻倍，
EXISTS 仍是 1 行 —— 只有这种样本有区分度（CHUNK_SIZE=800，所以正文要写到 2700 字左右）。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

OUT = Path(__file__).parent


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
    token = f"B310BODY{stamp}"
    # 正文要跨过多个分块（CHUNK_SIZE=800）：标记分散在三段里，
    # 这样「同一篇文献多块命中」才有可能被验到。
    filler = "The melt pool geometry was recorded with a high speed camera under argon. "
    body = "".join(
        filler * 11 + f" Marker {token} appears in segment {index}. " for index in range(1, 4)
    )
    make(
        OUT / f"body-{stamp}.pdf",
        title=f"B310 body search sample {stamp}",
        doi=f"10.1016/j.b310.2026.{stamp}",
        body=body,
    )


if __name__ == "__main__":
    main()
