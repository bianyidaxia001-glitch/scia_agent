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
import logging
import os
import uuid

from app.services import storage

logger = logging.getLogger(__name__)


def images_prefix(document_id: uuid.UUID) -> str:
    """该文献图表的存储前缀，删除文献时按它整目录清理。"""
    return f"pdf-images/{document_id}"


# 浏览器能直接显示的位图格式。之外的（JPX/JPEG2000、TIFF、JBIG2…）
# 必须转码，否则接口返回 200，页面上却是一片空白。
# 实测：11.15 那篇中文期刊论文的三张图全是 JPXDecode，
# Chrome / Edge 都不支持，抽出来「有 3 张」但一张都看不见。
_WEB_IMAGE_EXTS = {"png", "jpeg", "jpg", "gif", "webp", "bmp"}


def _to_web_bytes(fitz, doc, xref: int, base_image: dict) -> tuple[bytes, str]:
    """把非浏览器格式的内嵌图转成 PNG；已经是 web 格式的原样返回。"""
    image_bytes = base_image["image"]
    image_ext = base_image["ext"]
    if image_ext.lower() in _WEB_IMAGE_EXTS:
        return image_bytes, image_ext

    pix = fitz.Pixmap(doc, xref)
    # CMYK（4 通道且不带 alpha）不能直接存 PNG，先转 RGB
    if pix.colorspace is None or pix.n - pix.alpha >= 4:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    return pix.tobytes("png"), "png"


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
                image_bytes, image_ext = _to_web_bytes(fitz, doc, xref, base_image)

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
        # 用 logger 而不是 print：print 走 stdout，不带级别、不进日志文件、
        # 也不会被 logging 的脱敏过滤器处理（这里可能带文件路径与异常详情）。
        logger.warning("提取图片出错（已回滚该文献的图表）：%s", exc, exc_info=True)
        # 已经写进去的部分图留着没意义（列表没返回，前端也看不到），清掉
        clear_images(document_id)
        return []

    return image_urls
