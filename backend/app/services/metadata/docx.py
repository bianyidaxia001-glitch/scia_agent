"""Word（.docx）正文抽取（问答附件用）。

边界说明（与 PDF 抽取保持一致的口径）：
- 抽取的是**文档正文文本**：段落按顺序拼接，表格以「行内用 | 分隔」的形式保留并标注「[表格 n]」，
  使模型能区分表格与正文；
- **不含**页眉/页脚、脚注/尾注与批注（这些多为页码与修订信息，属于检索噪声）；
- **不支持**旧版二进制 `.doc`（格式完全不同，需 LibreOffice/Word 转换后才能解析）与
  纯图片（扫描件）文档——抽不到文本时由调用方返回明确的 422，而不是静默入库空附件。
"""

from pathlib import Path

from app.services.metadata.pdf import MetadataExtractionError


class DocxExtractionError(MetadataExtractionError):
    """Word 文档无法解析（损坏、加密、非 docx 格式）。"""


def extract_docx_text(path: Path) -> str:
    """抽取 .docx 正文文本（段落 + 表格）。"""
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:  # pragma: no cover - 依赖已在 requirements 中固定
        raise DocxExtractionError("缺少 python-docx 依赖，无法解析 Word 文档") from exc

    try:
        document = DocxDocument(str(path))
    except DocxExtractionError:
        raise
    except Exception as exc:
        raise DocxExtractionError(f"Word 文档解析失败：{exc}") from exc

    blocks: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            blocks.append(text)

    for index, table in enumerate(document.tables, start=1):
        rows: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            blocks.append(f"[表格 {index}]\n" + "\n".join(rows))

    return "\n\n".join(blocks)
