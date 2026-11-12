import io
from docx import Document
from docx.shared import Inches


def convert_pdf_to_docx(pdf_path: str) -> io.BytesIO:
    # 用 pymupdf 而非 fitz：fitz 这个别名已被官方标记为弃用
    import pymupdf as fitz
    from pypdf import PdfReader

    doc = Document()
    doc.add_paragraph(
        "【系统提示】：PDF 转 Word 无法做到排版 100% 不变，以下内容已尽力保留标题层级与图片位置，排版可能发生变化。")

    try:
        # 1. 用 pypdf 拿大纲（书签），建立标题映射
        reader = PdfReader(pdf_path)
        outline = reader.outline
        headings = set()
        for item in outline:
            if isinstance(item, list):
                for subitem in item:
                    if isinstance(subitem, dict) and '/Title' in subitem:
                        headings.add(subitem['/Title'])
            elif isinstance(item, dict) and '/Title' in item:
                headings.add(item['/Title'])

        # 2. 用 fitz 逐页提取文字和图片
        pdf = fitz.open(pdf_path)
        for page in pdf:
            # 放文字
            text = page.get_text("text")
            lines = text.split('\n')
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                # 命中了书签大纲才算标题，否则全按正文处理
                if line in headings:
                    doc.add_heading(line, level=2)
                else:
                    doc.add_paragraph(line)

            # 放图片
            for img in page.get_images(full=True):
                pix = pdf.extract_image(img[0])
                stream = io.BytesIO(pix["image"])
                doc.add_picture(stream, width=Inches(5.5))

        pdf.close()
    except Exception as e:
        doc.add_paragraph(f"PDF 解析出现异常：{str(e)}")

    output = io.BytesIO()
    doc.save(output)
    output.seek(0)
    return output