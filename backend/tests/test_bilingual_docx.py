"""双语对照 Word 导出测试。

## 守什么

1. **产出是真 docx**：开头必须是 `PK`（docx 是 zip）。有人可能改成
   直接吐 HTML 或 RTF，Word 也"能打开"，但那不是 docx。
2. **两列表格 + 行数正确**：原文和译文必须同格同行，错一行就是
   "第二段译文配第一段原文"，比不导更糟。
3. **未翻的段要写「（未翻译）」而不是留空**：留空看起来像渲染失败。
4. **序号要进正文**：口头指代「第 12 段」时得能对上。
5. **中文字体要设 `w:eastAsia`**：只设 `font.name` 对中文无效，
   在 Word 里会显示成宋体 —— 这是个静默失效，必须断言。
"""

from __future__ import annotations

import io
import zipfile

import pytest
from docx import Document

from app.services.bilingual_docx import BilingualPair, build_bilingual_docx


def _pairs(n: int, untranslated: tuple[int, ...] = ()) -> list[BilingualPair]:
    return [
        BilingualPair(
            index=i,
            source=f"Source paragraph {i}.",
            target=None if i in untranslated else f"第 {i} 段译文。",
        )
        for i in range(n)
    ]


def _load(data: io.BytesIO) -> Document:
    return Document(io.BytesIO(data.getvalue()))


class TestDocxShape:
    def test_产出是合法_zip(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(3))
        assert buf.getvalue()[:2] == b"PK"

    def test_能被_zipfile_打开且含_word_目录(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(2))
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            names = zf.namelist()
        assert any(n.startswith("word/") for n in names), names

    def test_能被_docx_重新读回(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(2))
        doc = _load(buf)
        assert len(doc.paragraphs) >= 2

    def test_空段列表也能生成且只留表头(self) -> None:
        buf = build_bilingual_docx("空文献", [])
        doc = _load(buf)
        assert len(doc.tables) == 1
        assert len(doc.tables[0].rows) == 1  # 只有表头


class TestTable:
    def test_两列(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(3))
        doc = _load(buf)
        assert len(doc.tables[0].columns) == 2

    def test_行数等于段数加表头(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(5))
        doc = _load(buf)
        assert len(doc.tables[0].rows) == 6

    def test_表头是原文与译文(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(1))
        doc = _load(buf)
        header = doc.tables[0].rows[0].cells
        assert header[0].text.strip() == "原文"
        assert header[1].text.strip() == "译文"

    def test_表头可自定义_中译英时反过来(self) -> None:
        buf = build_bilingual_docx(
            "标题", _pairs(1), source_label="中文", target_label="English"
        )
        doc = _load(buf)
        header = doc.tables[0].rows[0].cells
        assert header[0].text.strip() == "中文"
        assert header[1].text.strip() == "English"

    def test_原文与译文同行对齐_不串行(self) -> None:
        """最关键的一条：第 i 行的左格是 i 的原文、右格是 i 的译文。"""
        buf = build_bilingual_docx("标题", _pairs(6))
        doc = _load(buf)
        rows = doc.tables[0].rows[1:]
        for i, row in enumerate(rows):
            assert f"Source paragraph {i}." in row.cells[0].text
            assert f"第 {i} 段译文。" in row.cells[1].text

    def test_序号写进原文格(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(3))
        doc = _load(buf)
        assert "[0]" in doc.tables[0].rows[1].cells[0].text
        assert "[2]" in doc.tables[0].rows[3].cells[0].text


class TestUntranslated:
    def test_未翻的段写未翻译而不是留空(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(3, untranslated=(1,)))
        doc = _load(buf)
        cell = doc.tables[0].rows[2].cells[1]
        assert cell.text.strip() == "（未翻译）"

    def test_空串也当未翻译(self) -> None:
        pairs = [
            BilingualPair(0, "abc", ""),
            BilingualPair(1, "def", "   "),
        ]
        buf = build_bilingual_docx("标题", pairs)
        doc = _load(buf)
        assert doc.tables[0].rows[1].cells[1].text.strip() == "（未翻译）"
        assert doc.tables[0].rows[2].cells[1].text.strip() == "（未翻译）"

    def test_说明行统计未翻段数(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(4, untranslated=(0, 2)))
        doc = _load(buf)
        note = " ".join(p.text for p in doc.paragraphs)
        assert "其中 2 段未翻译" in note

    def test_全译时不出现未翻译字样(self) -> None:
        buf = build_bilingual_docx("标题", _pairs(3))
        doc = _load(buf)
        note = " ".join(p.text for p in doc.paragraphs)
        assert "未翻译" not in note


class TestContent:
    def test_标题进文档(self) -> None:
        buf = build_bilingual_docx("金融市场一体化研究", _pairs(1))
        doc = _load(buf)
        assert any("金融市场一体化研究" in p.text for p in doc.paragraphs)

    def test_空标题用占位而不是崩(self) -> None:
        buf = build_bilingual_docx("", _pairs(1))
        doc = _load(buf)
        assert len(doc.tables) == 1

    def test_长段落不截断(self) -> None:
        long_text = "很长的原文。" * 400
        buf = build_bilingual_docx("标题", [BilingualPair(0, long_text, "译文")])
        doc = _load(buf)
        assert len(doc.tables[0].rows[1].cells[0].text) > 2000


class TestFont:
    def test_中文字体设了_eastAsia(self) -> None:
        """只设 font.name 对中文无效 —— Word 会回落到主题字体（通常宋体）。

        这是个静默失效：docx 能生成、能打开、看着"没问题"，
        但和预期的「微软雅黑」不一致。必须断言 XML 里真有 w:eastAsia。
        """
        buf = build_bilingual_docx("标题", _pairs(1))
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        assert "eastAsia" in xml
        assert "微软雅黑" in xml


class TestPairDataclass:
    def test_字段顺序与类型(self) -> None:
        p = BilingualPair(index=3, source="a", target=None)
        assert p.index == 3
        assert p.source == "a"
        assert p.target is None

    def test_frozen_不可改(self) -> None:
        p = BilingualPair(0, "a", "b")
        with pytest.raises(Exception):
            p.index = 9  # type: ignore[misc]
