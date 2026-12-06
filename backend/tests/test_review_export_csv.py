"""抽取表 CSV 导出（B4-3）的测试。

这一组守的是「Excel 打开能读」这件事本身 —— 而它有四个静默失败点：

1. **没有 BOM** → 中文 Windows 的 Excel 按 GBK 解码，整片乱码（文件本身没错）；
2. **换行是 LF** → 老版本 Excel 会把整行挤进一格；
3. **手拼逗号** → 内容里有逗号就把列错位，而且看起来「只是多了两列」；
4. **公式没挡** → 以 `=` 开头的标题在 Excel 里会被执行（CSV 注入）。

前三条都有确定性断言（字节级），第四条用真实构造的恶意内容验。
"""

from __future__ import annotations

import csv
import io
from types import SimpleNamespace

import pytest

from app.core.errors import ApiError
from app.services import review_export

REVIEWS = "/api/v1/reviews"


def _cell(text="", status="ok", keys=None):
    return {
        "text": text,
        "keys": keys if keys is not None else (["K1"] if text else []),
        "invalid_keys": [],
        "status": status,
    }


def _review(*, table_status="ok", rows=None):
    content = {
        "sections": [{"heading": "研究现状", "content": "正文 [K1]"}],
        "extraction_table": {
            "status": table_status,
            "reason": None if table_status == "ok" else "模型调用失败",
            "dimensions": ["方法", "样本"],
            "rows": rows
            if rows is not None
            else [
                {
                    "document_id": "d1",
                    "document_title": "激光粉末床熔融致密度研究",
                    "year": 2024,
                    "venue": "Additive Manufacturing",
                    "cells": {
                        "方法": _cell("激光功率 200–300 W", keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                },
                {
                    "document_id": "d2",
                    "document_title": "扫描速度对孔隙率的影响",
                    "year": 2023,
                    "venue": "JMP",
                    "cells": {
                        "方法": _cell("同轴送粉", status="unsourced", keys=[]),
                        "样本": _cell("30 组试样", status="edited"),
                    },
                    "note": "模型未返回这篇的抽取结果",
                },
            ],
            "summary": {"documents": 2, "cells": 4, "ok": 1, "unsourced": 1, "not_reported": 1},
            "model": "stub",
            "prompt_version": "v1",
        },
    }
    return SimpleNamespace(
        title="激光熔覆致密度研究综述",
        topic="激光熔覆 致密度",
        document_count=2,
        chunk_count=4,
        model="stub",
        prompt_version="v1",
        content=content,
    )


def _parse(text: str) -> list[list[str]]:
    """按 Excel 的方式解析回来（**先剥 BOM**，否则第一列第一格带 \\ufeff）。"""
    assert text.startswith(review_export.CSV_BOM), "导出必须以 BOM 开头"
    body = text[len(review_export.CSV_BOM) :]
    return list(csv.reader(io.StringIO(body)))


class TestCsvBasics:
    def test_bom_present(self):
        text = review_export.to_extraction_csv(_review())
        assert text.startswith("\ufeff")
        # BOM 是 UTF-8 的 `EF BB BF` 三字节，不是字符串层面的假象
        assert text.encode("utf-8")[:3] == b"\xef\xbb\xbf"

    def test_crlf_line_endings(self):
        text = review_export.to_extraction_csv(_review())
        assert "\r\n" in text
        # 不允许出现「孤立的 LF」（\r\n 之外的）
        assert text.replace("\r\n", "").count("\n") == 0

    def test_header_matches_dimensions(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert rows[0] == ["文献", "年份", "期刊", "方法", "样本", "备注"]

    def test_row_count_and_order(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert len(rows) == 3
        assert rows[1][0] == "激光粉末床熔融致密度研究"
        assert rows[2][0] == "扫描速度对孔隙率的影响"

    def test_cell_text_identical_to_word_export(self):
        """CSV 与 Word 的格子文字必须逐字一致 —— 三份材料会被对照着看。"""
        review = _review()
        rows = _parse(review_export.to_extraction_csv(review))
        dims, records = review_export.extraction_records(review.content)
        for index, record in enumerate(records, start=1):
            for column, dimension in enumerate(dims, start=3):
                assert rows[index][column] == record[dimension]


class TestCsvCellRendering:
    def test_not_reported_rendered_as_weixie(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert rows[1][4] == "未写"

    def test_unsourced_marked(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert rows[2][3] == "同轴送粉（无来源）"

    def test_edited_marked(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert rows[2][4] == "30 组试样（人工修改）"

    def test_cleared_distinct_from_not_reported(self):
        """人工清空必须有自己的说法，不能与「原文未写」混。"""
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": "一篇",
                    "year": 2024,
                    "venue": "",
                    "cells": {
                        "方法": _cell("", status="cleared"),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert rows[1][3] == "已人工清空"
        assert rows[1][4] == "未写"
        assert rows[1][3] != rows[1][4]

    def test_keys_kept_in_csv(self):
        rows = _parse(review_export.to_extraction_csv(_review()))
        assert "[K1]" in rows[1][3]


class TestCsvEscaping:
    def test_comma_and_quote_do_not_break_columns(self):
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": '带,逗号与"引号"的标题',
                    "year": 2024,
                    "venue": "AM, Inc.",
                    "cells": {
                        "方法": _cell('说 "A, B" 两种', keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert len(rows[0]) == 6, "列数不能因为内容里的逗号变多"
        assert rows[1][0] == '带,逗号与"引号"的标题'
        assert rows[1][2] == "AM, Inc."
        assert rows[1][3].startswith('说 "A, B" 两种')

    def test_newline_in_cell_quoted(self):
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": "多行",
                    "year": 2024,
                    "venue": "",
                    "cells": {
                        "方法": _cell("第一行\n第二行", keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        text = review_export.to_extraction_csv(review)
        rows = _parse(text)
        assert rows[1][3] == "第一行\n第二行 [K1]"
        # 内容里的换行不能变成新的 CSV 行
        assert len(rows) == 2


class TestCsvInjection:
    """CSV 注入：单元格以 `=` `+` `-` `@` 开头时，Excel 会当成公式执行。

    单元格来自「模型生成 + 用户可编辑」，综述在课题组内共享 —— 这是真风险。
    """

    @pytest.mark.parametrize(
        "payload",
        [
            '=HYPERLINK("http://evil.example","点我")',
            "=cmd|'/c calc'!A1",
            "@SUM(1+1)",
            "+1+1",
            "-2+3",
        ],
    )
    def test_formula_prefix_neutralised(self, payload):
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": payload,
                    "year": 2024,
                    "venue": "",
                    "cells": {
                        "方法": _cell(payload, keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert rows[1][0].startswith("'"), "标题必须以 ' 开头，才不会被当公式"
        assert rows[1][3].startswith("'")

    def test_pure_number_untouched(self):
        """**整格就是一个数字**时保持原样：加 `'` 会把它变成文本、丢掉可计算性。"""
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": "-0.5",
                    "year": -1,  # 极端但合法：说明年份列也走同一条判断
                    "venue": "",
                    "cells": {
                        "方法": _cell("3.2", keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert rows[1][0] == "-0.5"

    def test_number_with_suffix_is_escaped(self):
        """带角标的数值不是数字（`-3.2 [K1]`）—— Excel 会当公式算成 `#NAME?`。

        这类格子加 `'` 是**有代价**的（用户会看到 `'-3.2 [K1]`），
        但比打开后一片 `#NAME?` 强：至少内容完整可读。
        """
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": "负数测量值",
                    "year": 2024,
                    "venue": "",
                    "cells": {
                        "方法": _cell("-3.2", keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert rows[1][3] == "'-3.2 [K1]"

    def test_leading_space_is_safe(self):
        """前导空格不会触发公式，不必加前缀（加了反而脏数据）。"""
        review = _review(
            rows=[
                {
                    "document_id": "d1",
                    "document_title": " = 这不是公式",
                    "year": 2024,
                    "venue": "",
                    "cells": {
                        "方法": _cell("正常内容", keys=["K1"]),
                        "样本": _cell("", status="not_reported"),
                    },
                    "note": "",
                }
            ]
        )
        rows = _parse(review_export.to_extraction_csv(review))
        assert rows[1][0] == " = 这不是公式"


class TestCsvErrors:
    def test_missing_table_raises_422(self):
        with pytest.raises(ApiError) as excinfo:
            review_export.to_extraction_csv(_review(table_status="unavailable"))
        assert excinfo.value.status_code == 422
        assert excinfo.value.code == "EXTRACTION_TABLE_MISSING"

    def test_no_extraction_key_raises(self):
        review = _review()
        review.content = {"sections": []}
        with pytest.raises(ApiError):
            review_export.to_extraction_csv(review)


class TestCsvFilename:
    def test_has_timestamp_and_extension(self):
        name = review_export.csv_filename(_review())
        assert name.endswith(".csv")
        assert "抽取表" in name
        assert name.startswith("激光熔覆致密度研究综述-")

    def test_illegal_chars_replaced(self):
        review = _review()
        review.title = 'a/b\\c:d*e?f"g<h>i|j'
        name = review_export.csv_filename(review)
        for char in '/\\:*?"<>|':
            assert char not in name.split("-抽取表")[0]


class TestCsvApi:
    def _make(self, db, user):
        from app.models.review import Review

        review = Review(
            title="激光熔覆致密度研究综述",
            topic="激光熔覆",
            status="completed",
            owner_id=user.id,
            doc_ids=[],
            document_count=2,
            chunk_count=4,
            content=_review().content,
        )
        db.add(review)
        db.commit()
        db.refresh(review)
        return review

    def test_returns_csv_with_bom(self, client, db, make_user, bearer):
        user = make_user(email="b43-a@imut.edu.cn")
        review = self._make(db, user)

        resp = client.get(f"{REVIEWS}/{review.id}/extraction/export", headers=bearer(user))
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/csv")
        assert resp.content[:3] == b"\xef\xbb\xbf"
        disposition = resp.headers["content-disposition"]
        assert "filename*=UTF-8''" in disposition
        # 中文标题必须被百分号编码，不能直接塞进 filename=
        assert "%E6%8A%BD" in disposition or "filename=extraction.csv" in disposition

    def test_audit_records_csv(self, client, db, make_user, bearer):
        from sqlalchemy import select

        from app.models.audit import AuditLog

        user = make_user(email="b43-b@imut.edu.cn")
        review = self._make(db, user)
        client.get(f"{REVIEWS}/{review.id}/extraction/export", headers=bearer(user))

        db.expire_all()
        row = db.scalars(
            select(AuditLog).where(AuditLog.action == "review.export")
        ).all()[-1]
        assert row.detail["format"] == "csv"
        assert row.detail["table"] == "extraction"

    def test_other_user_404(self, client, db, make_user, bearer):
        owner = make_user(email="b43-c1@imut.edu.cn")
        other = make_user(email="b43-c2@imut.edu.cn")
        review = self._make(db, owner)
        resp = client.get(f"{REVIEWS}/{review.id}/extraction/export", headers=bearer(other))
        assert resp.status_code == 404

    def test_no_table_422(self, client, db, make_user, bearer):
        user = make_user(email="b43-d@imut.edu.cn")
        review = self._make(db, user)
        review.content = {"sections": []}
        db.commit()

        resp = client.get(f"{REVIEWS}/{review.id}/extraction/export", headers=bearer(user))
        assert resp.status_code == 422
        assert resp.json()["code"] == "EXTRACTION_TABLE_MISSING"
