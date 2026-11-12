import os
import uuid
import io
from app.services import storage


def extract_images_from_pdf(pdf_path: str, owner_id: int) -> list:
    # 延迟导入：即使未安装，也不影响其他模块与整个应用的启动
    # 用 pymupdf 而非 fitz：fitz 这个别名已被官方标记为弃用
    import pymupdf as fitz

    if not os.path.exists(pdf_path):
        return []

    image_urls = []

    try:
        doc = fitz.open(pdf_path)
        for page_index in range(len(doc)):
            page = doc[page_index]
            image_list = page.get_images(full=True)

            for img in image_list:
                xref = img[0]
                base_image = doc.extract_image(xref)
                image_bytes = base_image["image"]
                image_ext = base_image["ext"]

                # 存入项目自带的 storage 中
                stored = storage.save_stream(
                    io.BytesIO(image_bytes),
                    filename=f"{uuid.uuid4().hex}.{image_ext}",
                    owner_id=owner_id,
                    prefix="pdf-images",
                )
                # 返回带鉴权接口的地址
                image_urls.append(f"/api/v1/pdf_images/{stored.key}")

        doc.close()
    except Exception as e:
        print(f"提取图片出错: {e}")
        return []

    return image_urls