"""从文献 PDF 中抽取内嵌图片。

两个关键设计（都是踩过坑之后定的）：

1. **存储路径按 document_id 分层**：`pdf-images/{document_id}/{owner}/{hash}.png`。
   早先按 `pdf-images/{owner_id}/` 存，结果删文献时无法判断哪些图是它的
   （owner 是用户不是文献），只能留着——图表在磁盘上无限堆积。
   按 document_id 分层之后，「删文献 → 删该目录」是一步到位的关系。

2. **幂等**：每次提取先清空该文献的旧图表再重抽。
   早先每次调用都追加一份，同一篇抽 6 次就存 6 份重复 png。
"""

import io
import os
import uuid

from app.services import storage


def images_prefix(document_id: uuid.UUID) -> str:
    """该文献图表的存储前缀，删除文献时按它整目录清理。"""
    return f"pdf-images/{document_id}"


def clear_images(document_id: uuid.UUID) -> int:
    """清空该文献已提取的图表，返回删除数量。提取前与删除文献时都会用到。"""
    return storage.delete_tree(images_prefix(document_id))


def extract_images_from_pdf(
    pdf_path: str,
    *,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> list[str]:
    """抽取 PDF 内嵌图片，返回可访问的接口路径列表。

    只抽**内嵌位图**（JPEG/PNG 之类被嵌入页面的图像对象）；
    用矢量线条画的曲线图不在其中——这类图在 PDF 里是路径指令不是图像对象，
    抽取不到属正常，返回空列表而不是报错。
    """
    # 延迟导入：即使未安装，也不影响其他模块与整个应用的启动
    # 用 pymupdf 而非 fitz：fitz 这个别名已被官方标记为弃用
    import pymupdf as fitz

    if not os.path.exists(pdf_path):
        return []

    # 先清后建，保证同一篇文献反复提取不会堆文件
    clear_images(document_id)

    image_urls: list[str] = []
    prefix = images_prefix(document_id)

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

                stored = storage.save_stream(
                    io.BytesIO(image_bytes),
                    filename=f"{uuid.uuid4().hex}.{image_ext}",
                    owner_id=owner_id,
                    prefix=prefix,
                )
                # 返回带鉴权接口的地址（含 /api/v1 前缀，前端取图时需剥掉）
                image_urls.append(f"/api/v1/pdf_images/{stored.key}")

        doc.close()
    except Exception as exc:  # noqa: BLE001 —— 单篇解析失败不该让接口 500
        print(f"提取图片出错: {exc}")
        # 已经写进去的部分图留着没意义（列表没返回，前端也看不到），清掉
        clear_images(document_id)
        return []

    return image_urls
