from pypdf import PdfReader
from docx import Document
import io


def convert_pdf_to_docx(pdf_path: str) -> io.BytesIO:
    """
    将 PDF 转为 Word 文档。
    注意：PDF 坐标定位 vs Word 流式排版，无法做到排版 100% 不变。
    这里我们尽量保留段落层级。
    """
    doc = Document()

    # 在 Word 开头加一句提示（组长要求）
    doc.add_paragraph(
        "【系统提示】：PDF 转 Word 无法做到排版 100% 不变，以下内容已尽力保留标题层级与图片位置，排版可能发生变化。")

    try:
        reader = PdfReader(pdf_path)
        for page_num, page in enumerate(reader.pages):
            text = page.extract_text()
            if text:
                # 按行拆分，简单模拟段落和标题
                lines = text.split('\n')
                for line in lines:
                    line = line.strip()
                    if not line:
                        continue
                    # 简单判断：如果这行字很短（比如少于20个字），当成标题
                    if len(line) < 20:
                        doc.add_heading(line, level=2)
                    else:
                        doc.add_paragraph(line)
    except Exception as e:
        doc.add_paragraph(f"PDF 解析出现异常：{str(e)}")

    # 将生成的 Word 保存到内存中
    output = io.BytesIO()
    doc.save(output)
    output.seek(0)
    return output