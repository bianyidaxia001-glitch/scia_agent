import os
import uuid


def extract_images_from_pdf(pdf_path: str, output_dir: str = "temp_images") -> list:
    import fitz  # 延迟导入，防止未装库时整个系统崩溃

    if not os.path.exists(pdf_path):
        return []

    # 确保输出目录存在
    os.makedirs(output_dir, exist_ok=True)
    image_urls = []

    try:
        # 打开 PDF
        doc = fitz.open(pdf_path)
        for page_index in range(len(doc)):
            page = doc[page_index]
            # 获取页面上的图片
            image_list = page.get_images(full=True)

            for img_index, img in enumerate(image_list):
                xref = img[0]
                base_image = doc.extract_image(xref)
                image_bytes = base_image["image"]
                image_ext = base_image["ext"]

                # 生成唯一文件名
                filename = f"{uuid.uuid4().hex}.{image_ext}"
                filepath = os.path.join(output_dir, filename)

                # 保存图片
                with open(filepath, "wb") as f:
                    f.write(image_bytes)

                # 返回给前端的 URL 路径
                image_urls.append(f"/static/{output_dir}/{filename}")

        doc.close()
    except Exception as e:
        print(f"提取图片出错: {e}")
        return []

    return image_urls