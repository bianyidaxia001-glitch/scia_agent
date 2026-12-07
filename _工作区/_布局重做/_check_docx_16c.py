#!/usr/bin/env python
"""检查导出的 .docx 里「表格 / 插图 / 公式」是否真的在（B4-16c 验收用）。

用法: python _check_docx_16c.py <docx 路径>

输出一行 JSON，字段含义见 `main()`。
"""
from __future__ import annotations

import json
import sys

M_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def main(path: str) -> int:
    from docx import Document

    document = Document(path)
    body = document.element.body
    xml = body.xml

    paragraphs = list(document.paragraphs)
    texts = [p.text for p in paragraphs]

    numbers = [t for t in texts if t.startswith("\t") and "(" in t]
    captions = [t for t in texts if t.strip().startswith("图 ")]

    tables = []
    for table in document.tables:
        merged = False
        if len(table.rows) > 1 and len(table.columns) > 1:
            try:
                merged = table.cell(1, 0)._tc is table.cell(1, 1)._tc
            except Exception:
                merged = False
        tables.append(
            {
                "style": table.style.name if table.style is not None else "",
                "rows": len(table.rows),
                "cols": len(table.columns),
                "header": [c.text for c in table.rows[0].cells] if len(table.rows) else [],
                "merged_second_row": merged,
            }
        )

    shapes = [
        {
            "width_in": round(shape.width.inches, 2),
            "height_in": round(shape.height.inches, 2),
        }
        for shape in document.inline_shapes
    ]

    bold_runs = sum(
        1 for p in paragraphs for r in p.runs if r.bold and r.text.strip() != ""
    )

    result = {
        "tables": tables,
        "images": shapes,
        "omath": xml.count("<m:oMath"),
        "omathpara": xml.count("oMathPara"),
        "numbers": [n.strip() for n in numbers],
        "captions": [c.strip() for c in captions],
        "bold_runs": bold_runs,
        # 正文里出现字面量标签 = 富文本被判成纯文本（最典型的一种错）
        "literal_tags": ("<p>" in "".join(texts)) or ("<img" in "".join(texts)),
        # 公式源码（降级到 ③ 档时才会有）
        "formula_source": "$$" in "".join(texts),
        "chars": sum(len(t) for t in texts),
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"error": "用法: _check_docx_16c.py <docx>"}))
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
