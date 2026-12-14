"""PPT 在线修改（D7）。

## 需求来源

11.15 会议需求方原话：
> 「然后就是生成讲解稿，然后查看综述、查看论文，导出 PPT，再制作 PPT 吧，
>   也可以加个 PPT 修改的功能。你不管是接 MCP、WPS 的还是啥的，就做这个修改。」

决策 D-06 定为**本地 python-pptx 实现**，不接 WPS / MCP：
不需要会员费、不需要外部 Key、没有云端往返。

## 能力边界（如实标注，不吹）

能改：文字（含表格单元格）、删除页、调整页序、主题强调色、演讲者备注。
不能改：整套母版版式（换主题色板可以，换母版不行）。

## 为什么操作是「列表 + 顺序应用」而不是一堆独立接口

一次上传只能改一轮，中间不落盘。用户改完文字又想删一页，如果拆成几个接口，
就得先下回来再传上去，前端要维护中间文件。列表模式一次到位。
"""

from __future__ import annotations

import io
import logging
import re
from typing import Any

from app.core.errors import ApiError

logger = logging.getLogger(__name__)

# 强调色只接受 6 位 hex，避免把非法值写进 XML 让 PowerPoint 打不开
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def pptx_available() -> tuple[bool, str]:
    """python-pptx 是否可用。与 achievement.py 保持同一判定口径。"""
    try:
        import pptx  # noqa: F401
    except Exception as exc:  # pragma: no cover - 环境相关
        return False, f"未安装 python-pptx：{exc}"
    return True, ""


def _require_pptx() -> None:
    ok, reason = pptx_available()
    if not ok:
        raise ApiError(
            503,
            "PPTX_NOT_INSTALLED",
            reason,
            {"how_to_fix": 'pip install "python-pptx>=1.0,<2.0"'},
        )


def _iter_shapes(shapes):
    """递归遍历形状，展开组合形状。

    组合形状（GroupShape）里的文字用 `slide.shapes` 直接遍历拿不到，
    这是 python-pptx 的常见坑 —— 不解包的话「替换文字」对组合里的内容无效。
    """
    for shape in shapes:
        yield shape
        if hasattr(shape, "shapes"):
            yield from _iter_shapes(shape.shapes)


def _slide_title(slide) -> str:
    """取一页的标题文字，取不到就退回第一个非空文本框的前 40 字。"""
    try:
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            text = slide.shapes.title.text_frame.text.strip()
            if text:
                return text
    except Exception:
        pass
    for shape in _iter_shapes(slide.shapes):
        if getattr(shape, "has_text_frame", False):
            text = shape.text_frame.text.strip()
            if text:
                return text.splitlines()[0][:40]
    return ""


def inspect(data: bytes) -> dict[str, Any]:
    """读取 PPT 结构，供前端展示「改之前长什么样」。

    Returns:
        {"slide_count": int, "slides": [{"index": 0, "title": str, "has_image": bool,
         "has_notes": bool, "text_chars": int}]}
    """
    _require_pptx()
    from pptx import Presentation

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise ApiError(
            400, "PPTX_UNREADABLE", f"这个文件打不开，可能不是 .pptx：{exc}"
        ) from exc

    slides = []
    for index, slide in enumerate(prs.slides):
        has_image = False
        text_chars = 0
        for shape in _iter_shapes(slide.shapes):
            if shape.shape_type == 13 or getattr(shape, "image", None) is not None:
                has_image = True
            if getattr(shape, "has_text_frame", False):
                text_chars += len(shape.text_frame.text)
        notes = ""
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        slides.append(
            {
                "index": index,
                "title": _slide_title(slide),
                "has_image": has_image,
                "has_notes": bool(notes),
                "text_chars": text_chars,
            }
        )

    return {"slide_count": len(slides), "slides": slides}


def _replace_in_frame(text_frame, old: str, new: str) -> int:
    """在一个文本框内替换文字，保留原有段落/run 结构。

    逐个 run 改优先，跨 run 的整段再补一次 —— 因为 PowerPoint 常把一个句子
    拆成多个 run（换字体、加粗都会拆），只按 run 改会漏掉跨 run 的词。
    """
    hits = 0
    for para in text_frame.paragraphs:
        for run in para.runs:
            if old in run.text:
                run.text = run.text.replace(old, new)
                hits += 1
        # 跨 run 的情形：整段包含目标但没有任何单个 run 包含
        if hits == 0 and old in para.text:
            joined = para.text.replace(old, new)
            if para.runs:
                para.runs[0].text = joined
                for rest in para.runs[1:]:
                    rest.text = ""
            else:
                para.text = joined
            hits += 1
    return hits


def _replace_in_table(table, old: str, new: str) -> int:
    hits = 0
    for row in table.rows:
        for cell in row.cells:
            if old in cell.text:
                for para in cell.text_frame.paragraphs:
                    for run in para.runs:
                        if old in run.text:
                            run.text = run.text.replace(old, new)
                            hits += 1
    return hits


def _apply_accent(prs, hex_color: str) -> int:
    """把强调色写入主题配色。

    `accent1` 是 PowerPoint 主题里「强调色 1」，改它会让所有引用主题色的
    形状（标题条、色块）一起变色，比逐个形状刷色可靠。
    """
    from pptx.dml.color import RGBColor

    rgb = RGBColor.from_string(hex_color.upper())
    changed = 0
    for master in [*prs.slide_masters]:
        # 主题色板存在 theme XML 里，python-pptx 没有高层 API，直接改 XML
        try:
            theme_part = master.part.part_related_by(
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
            )
            from lxml import etree

            root = etree.fromstring(theme_part.blob)
            ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
            for tag in ("accent1", "accent2"):
                for el in root.findall(f".//a:{tag}", ns):
                    for child in list(el):
                        el.remove(child)
                    srgb = etree.SubElement(el, f"{{{ns['a']}}}srgbClr")
                    srgb.set("val", str(rgb))
                    changed += 1
            theme_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        except Exception as exc:
            logger.warning("主题色写入失败（跳过，不影响其它操作）：%s", exc)
    return changed


def _reorder(prs, order: list[int]) -> None:
    """按给定索引重排幻灯片。

    python-pptx 没有官方 reorder，做法是操作 `sldIdLst`：
    取出对应 id 元素，按新顺序重新 append。
    """
    sld_id_lst = prs.slides._sldIdLst  # noqa: SLF001 - 官方未暴露，只能这样
    ids = list(sld_id_lst)
    if sorted(order) != list(range(len(ids))):
        raise ApiError(
            400,
            "PPTX_BAD_ORDER",
            f"页序必须是 0..{len(ids)-1} 的一种排列，收到 {order}",
        )
    for el in ids:
        sld_id_lst.remove(el)
    for idx in order:
        sld_id_lst.append(ids[idx])


def _delete_slides(prs, indices: list[int]) -> int:
    """删除指定页。从后往前删，避免索引位移。"""
    sld_id_lst = prs.slides._sldIdLst  # noqa: SLF001
    ids = list(sld_id_lst)
    removed = 0
    for idx in sorted(set(indices), reverse=True):
        if 0 <= idx < len(ids):
            sld_id_lst.remove(ids[idx])
            removed += 1
    if removed >= len(ids):
        raise ApiError(400, "PPTX_NO_SLIDE_LEFT", "不能把全部页都删掉，至少留一页")
    return removed


def revise(data: bytes, operations: list[dict[str, Any]]) -> tuple[bytes, dict[str, Any]]:
    """按顺序应用一组修改，返回 (新文件字节流, 执行报告)。

    报告里逐条给出「做了什么、命中几处」，前端据此提示用户，
    而不是改完什么都不说让人自己翻。
    """
    _require_pptx()
    from pptx import Presentation

    if not operations:
        raise ApiError(400, "PPTX_NO_OPERATION", "没有要执行的修改")

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception as exc:
        raise ApiError(
            400, "PPTX_UNREADABLE", f"这个文件打不开，可能不是 .pptx：{exc}"
        ) from exc

    report: list[dict[str, Any]] = []

    for op in operations:
        kind = op.get("kind")

        if kind == "replace_text":
            old = str(op.get("old") or "")
            new = str(op.get("new") or "")
            if not old:
                raise ApiError(400, "PPTX_BAD_OP", "replace_text 的 old 不能为空")
            hits = 0
            for slide in prs.slides:
                for shape in _iter_shapes(slide.shapes):
                    if getattr(shape, "has_text_frame", False):
                        hits += _replace_in_frame(shape.text_frame, old, new)
                    if getattr(shape, "has_table", False):
                        hits += _replace_in_table(shape.table, old, new)
                if slide.has_notes_slide:
                    hits += _replace_in_frame(
                        slide.notes_slide.notes_text_frame, old, new
                    )
            report.append(
                {"kind": kind, "old": old, "new": new, "hits": hits,
                 "ok": hits > 0}
            )

        elif kind == "delete_slides":
            indices = [int(x) for x in op.get("indices") or []]
            removed = _delete_slides(prs, indices)
            report.append({"kind": kind, "removed": removed, "ok": removed > 0})

        elif kind == "reorder":
            order = [int(x) for x in op.get("order") or []]
            _reorder(prs, order)
            report.append({"kind": kind, "order": order, "ok": True})

        elif kind == "set_accent":
            raw = str(op.get("color") or "")
            m = _HEX.match(raw)
            if not m:
                raise ApiError(
                    400, "PPTX_BAD_COLOR", f"颜色要 6 位 hex（如 1D4ED8），收到 {raw!r}"
                )
            changed = _apply_accent(prs, m.group(1))
            report.append(
                {"kind": kind, "color": f"#{m.group(1).upper()}", "changed": changed,
                 "ok": changed > 0}
            )

        elif kind == "set_notes":
            index = int(op.get("index") or 0)
            text = str(op.get("text") or "")
            slides = list(prs.slides)
            if not 0 <= index < len(slides):
                raise ApiError(400, "PPTX_BAD_INDEX", f"没有第 {index} 页")
            slides[index].notes_slide.notes_text_frame.text = text
            report.append({"kind": kind, "index": index, "ok": True})

        else:
            raise ApiError(400, "PPTX_UNKNOWN_OP", f"不认识的修改类型：{kind!r}")

    buffer = io.BytesIO()
    prs.save(buffer)
    logger.info("PPT 修改完成：%d 个操作", len(report))
    return buffer.getvalue(), {"operations": report, "slide_count": len(prs.slides._sldIdLst)}  # noqa: SLF001
