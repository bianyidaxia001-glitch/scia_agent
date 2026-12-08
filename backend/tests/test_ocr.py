"""扫描版 OCR 的单元测试（B3-29，2026-12-08）。

## 这个文件能测什么、不能测什么

**能测**：分页/空页/截断的编排、行合并的几何逻辑、引擎不可用时的降级、
「已有文字层不该 OCR」的守卫。

**不能测**：真实识别准确率。`rapidocr-onnxruntime` 是可选依赖（120MB），
CI 与这台机器上都可能没装。所以引擎层用桩替换，**只验编排**。

识别质量本身只能在装了引擎的机器上人工抽检 —— 这一点在
`docs/已知限制.md` 里要有对应条目，验收文档不得声称「识别准确率已达标」。

## 为什么单独抽 `_join_ocr_lines` 来测

它是整条链路里唯一有算法的部分（按 y 分组、组内按 x 排序）。
引擎返回顺序**不保证是阅读顺序**，而分块是按这段文本切的 ——
顺序错了，检索出来的句子语序就是乱的，且**不会报错**。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.services import ocr


def _box(x: float, y: float, w: float = 100.0, h: float = 20.0):
    """构造一个 OCR 检测框（四点，顺时针）。"""
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


# ---------------------------------------------------------------------------
# 一、行合并
# ---------------------------------------------------------------------------


def test_join_ocr_lines_merges_same_row():
    """同一 y 上的两块文字合成一行，顺序按 x。

    这是引擎的真实行为：一句话常被切成多个检测框（「激光选区熔化」+「增材制造」）。
    不合并会变成两行，分块切出来的句子首尾断开。
    """
    raw = [
        [_box(200, 10), "增材制造", 0.9],   # 故意把后面的先放
        [_box(10, 10), "激光选区熔化", 0.9],
    ]
    assert ocr._join_ocr_lines(raw) == "激光选区熔化增材制造"


def test_join_ocr_lines_splits_different_rows():
    """y 相差较大 → 两行。"""
    raw = [
        [_box(10, 10), "第一行", 0.9],
        [_box(10, 60), "第二行", 0.9],
    ]
    assert ocr._join_ocr_lines(raw) == "第一行\n第二行"


def test_join_ocr_lines_tolerates_baseline_jitter():
    """同一行内 y 差几像素（字的上下伸展）仍算同一行。

    `tolerance=10`。没有它时「g」「y」这类带下伸部的字会把一行拆成两行 ——
    实测英文文献里几乎每行都会触发。
    """
    raw = [
        [_box(10, 10), "Residual", 0.9],
        [_box(120, 17), "stress", 0.9],   # y 差 7，仍在容差内
    ]
    assert ocr._join_ocr_lines(raw) == "Residualstress"


def test_join_ocr_lines_handles_empty():
    """引擎什么都没识别到（返回 None 或 []）→ 空串，不是异常。"""
    assert ocr._join_ocr_lines(None) == ""
    assert ocr._join_ocr_lines([]) == ""


def test_join_ocr_lines_skips_bad_boxes():
    """框结构坏掉时不崩 —— 整体降级成「按返回顺序拼接」。

    引擎在不同版本下返回结构略有差异（有的版本 box 是 4 个点、有的是
    [x, y, w, h]）。解析失败就让这条退化成按顺序追加，
    比抛异常导致整页丢失好。
    """
    raw = [
        [None, "坏框", 0.5],
        [_box(10, 10), "好框", 0.9],
    ]
    result = ocr._join_ocr_lines(raw)
    assert "好框" in result
    assert "坏框" in result


# ---------------------------------------------------------------------------
# 二、引擎不可用时的降级
# ---------------------------------------------------------------------------


def test_is_available_is_boolean():
    """`is_available` 永远返回布尔，不抛异常（它会被界面频繁调用）。"""
    assert isinstance(ocr.is_available(), bool)


def test_recognize_pdf_raises_unavailable_when_engine_missing(monkeypatch, tmp_path):
    """引擎没装 → `OcrUnavailable`，不是 ImportError。

    调用方要靠这个类型区分「装个依赖就能用」和「这份 PDF 有问题」——
    前者给安装指引，后者让用户换文件。都抛 ImportError 的话，
    接口层只能笼统地返 500。
    """

    def _boom():
        raise ocr.OcrUnavailable("引擎不可用")

    monkeypatch.setattr(ocr, "_load_engine", _boom)

    # 造一个最小 PDF 以便走到 `_load_engine`
    import pymupdf

    doc = pymupdf.open()
    doc.new_page()
    pdf_path = tmp_path / "scan.pdf"
    doc.save(str(pdf_path))
    doc.close()

    with pytest.raises(ocr.OcrUnavailable):
        ocr.recognize_pdf(pdf_path)


def test_recognize_pdf_wraps_broken_file(tmp_path):
    """损坏的 PDF → `ValueError`（不是崩溃，也不是 OcrUnavailable）。"""
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")

    # 引擎即使不可用，也要先报「文件坏了」还是「引擎没装」？
    # 顺序上 `_load_engine` 在前（见实现），所以这里桩掉引擎，
    # 让流程走到「打开 PDF」那一步。
    original = ocr._load_engine
    ocr._load_engine = lambda: (lambda *_a, **_k: (None, 0.0))
    try:
        with pytest.raises(ValueError, match="PDF 无法打开"):
            ocr.recognize_pdf(broken)
    finally:
        ocr._load_engine = original


# ---------------------------------------------------------------------------
# 三、编排：空页、截断
# ---------------------------------------------------------------------------


def _make_pdf(tmp_path, pages: int) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    path = tmp_path / f"{pages}p.pdf"
    doc.save(str(path))
    doc.close()
    return path


class _FakeEngine:
    """按页返回不同内容的假引擎。

    `texts` 是每页要返回的文本列表；`None` 表示该页「什么都没识别到」。
    """

    def __init__(self, texts: list[str | None]):
        self.texts = texts
        self.calls = 0

    def __call__(self, _image_bytes):
        index = self.calls
        self.calls += 1
        text = self.texts[index] if index < len(self.texts) else None
        if text is None:
            return None, 0.0
        # 长文本要占满一行以上的框，避免被当作噪声
        return [[_box(10, 10, w=300), text, 0.95]], 0.1


def test_recognize_pdf_skips_blank_pages(tmp_path, monkeypatch):
    """空白页（识别不到字）记进 `pages_failed`，不产正文、不算失败退出。

    真实场景：一篇论文里总有整页插图。让整篇识别作废是错的。
    """
    pdf_path = _make_pdf(tmp_path, pages=3)
    engine = _FakeEngine(["激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究", None, "激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究"])
    monkeypatch.setattr(ocr, "_load_engine", lambda: engine)

    result = ocr.recognize_pdf(pdf_path)

    assert result.pages_total == 3
    assert result.pages_ok == 2
    assert result.pages_failed == [2]      # 页码从 1 开始
    # 用页标记断言而不是正文措辞：正文是同一段占位文本，靠它区分不出页
    assert "[第 1 页]" in result.text
    assert "[第 3 页]" in result.text
    assert "[第 2 页]" not in result.text  # 空页不产标记


def test_recognize_pdf_marks_page_numbers(tmp_path, monkeypatch):
    """正文前带 `[第 N 页]` 标记。

    分块按字符偏移切，没有页标记时用户拿到一段话无法回溯是哪一页。
    """
    pdf_path = _make_pdf(tmp_path, pages=2)
    engine = _FakeEngine(["激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究", "激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究"])
    monkeypatch.setattr(ocr, "_load_engine", lambda: engine)

    result = ocr.recognize_pdf(pdf_path)
    assert "[第 1 页]" in result.text
    assert "[第 2 页]" in result.text


def test_recognize_pdf_respects_max_pages(tmp_path, monkeypatch):
    """超过 `max_pages` 时截断，并**明确告知**还剩多少页。

    不静默截断：用户以为全篇都索引了，实际只有前 60 页 ——
    搜不到后半部分时无从判断原因。
    """
    pdf_path = _make_pdf(tmp_path, pages=5)
    engine = _FakeEngine(["激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究"] * 5)
    monkeypatch.setattr(ocr, "_load_engine", lambda: engine)

    result = ocr.recognize_pdf(pdf_path, max_pages=2)

    assert result.pages_total == 2
    assert result.pages_ok == 2
    assert result.truncated is True
    assert result.remaining_pages == 3
    assert any("剩余 3 页" in warn for warn in result.warnings)
    # 上限要显示实际生效值，不是写死的常量
    assert any("前 2 页" in warn for warn in result.warnings)


def test_recognize_pdf_warns_about_no_layout_analysis(tmp_path, monkeypatch):
    """必须带「不做版面还原」的提示（B3-29 约束④）。

    这条不是摆设：双栏文献的识别结果会左右串行，用户看到语序混乱的句子时
    要知道这是已知限制，而不是以为识别失败。
    """
    pdf_path = _make_pdf(tmp_path, pages=1)
    engine = _FakeEngine(["激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究"])
    monkeypatch.setattr(ocr, "_load_engine", lambda: engine)

    result = ocr.recognize_pdf(pdf_path)
    assert any("不做版面还原" in warn for warn in result.warnings)


def test_recognize_pdf_survives_single_page_failure(tmp_path, monkeypatch):
    """单页识别抛异常 → 记页码、继续下一页（不整篇失败）。"""
    pdf_path = _make_pdf(tmp_path, pages=3)

    class _FlakyEngine:
        def __init__(self):
            self.calls = 0

        def __call__(self, _image):
            index = self.calls
            self.calls += 1
            if index == 1:            # 第 2 页炸掉
                raise RuntimeError("模拟识别崩溃")
            return [[_box(10, 10, w=300), "激光选区熔化增材制造过程中的孔隙缺陷在线监测方法研究", 0.9]], 0.1

    monkeypatch.setattr(ocr, "_load_engine", lambda: _FlakyEngine())

    result = ocr.recognize_pdf(pdf_path)
    assert result.pages_ok == 2
    assert 2 in result.pages_failed


# ---------------------------------------------------------------------------
# 四、接口层的守卫（不依赖引擎）
# ---------------------------------------------------------------------------


def test_ocr_endpoint_rejects_document_without_fulltext(client, db, make_user, bearer, make_document):
    """没有原文文件 → 409 NO_FULLTEXT（而不是 500 或静默成功）。"""
    owner = make_user()
    document = make_document(owner=owner)
    document.file_key = None
    db.commit()

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/ocr", headers=bearer(owner)
    )

    assert resp.status_code == 409
    assert resp.json()["code"] == "NO_FULLTEXT"


def test_ocr_endpoint_rejects_pdf_with_text_layer(
    client, db, make_user, bearer, make_document, tmp_path, monkeypatch
):
    """有文字层 → 409 TEXT_LAYER_PRESENT，且**不启动引擎**。

    ## 为什么这个守卫重要

    OCR 的准确率必然低于直接读文本层。对一份能抽文本的 PDF 跑 OCR 是纯降级，
    而且很慢（200 DPI 下 60 页要一分钟）。用户点错了按钮时，
    应该得到「不需要 OCR」的明确回复，而不是等一分钟拿到更差的结果。

    ## 断言「没启动引擎」

    只断言状态码不够：如果实现先初始化了引擎再判断，用户仍然要等 1–2 秒
    的 ONNX 会话初始化。用 `is_available` 的调用计数来确认走了快捷路径。
    """
    from app.services import ocr as ocr_service

    owner = make_user()
    document = make_document(owner=owner)

    # 造一份有文字层的 PDF 并挂上去
    import pymupdf

    from app.services import storage

    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.insert_text((72, 72), "Laser powder bed fusion residual stress " * 8, fontsize=11)
    raw = doc.tobytes()
    doc.close()

    import io

    stored = storage.save_stream(
        io.BytesIO(raw), filename="text.pdf", owner_id=owner.id, max_bytes=10 * 1024 * 1024
    )
    document.file_key = stored.key
    db.commit()

    calls = {"n": 0}
    original = ocr_service.is_available

    def _counting():
        calls["n"] += 1
        return False   # 就算被调用也返回「不可用」，避免真去加载引擎

    monkeypatch.setattr(ocr_service, "is_available", _counting)

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/ocr", headers=bearer(owner)
    )

    assert resp.status_code == 409
    assert resp.json()["code"] == "TEXT_LAYER_PRESENT"
    assert calls["n"] == 0, "有文字层时不该检查引擎（说明判断顺序反了）"

    monkeypatch.setattr(ocr_service, "is_available", original)


def test_ocr_endpoint_returns_503_when_engine_missing(
    client, db, make_user, bearer, make_document, monkeypatch
):
    """扫描版 + 引擎没装 → 503 + 安装指引（不是 500）。"""
    from app.services import ocr as ocr_service
    from app.services import storage

    owner = make_user()
    document = make_document(owner=owner)

    # 空白 PDF（无文字层）
    from pypdf import PdfWriter

    import io

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)

    stored = storage.save_stream(
        io.BytesIO(buffer.getvalue()),
        filename="scan.pdf",
        owner_id=owner.id,
        max_bytes=10 * 1024 * 1024,
    )
    document.file_key = stored.key
    db.commit()

    monkeypatch.setattr(ocr_service, "is_available", lambda: False)

    resp = client.post(
        f"/api/v1/library/documents/{document.id}/ocr", headers=bearer(owner)
    )

    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "OCR_UNAVAILABLE"
    # 必须给出「怎么修」，否则用户只看到「不可用」
    assert "rapidocr" in body["message"]
