"""RIS 导入（B3-7）。

## 判据（计划表原话）

「三种 .ris 各导 3 条，字段进对（作者/年份/期刊/卷期页/DOI）」

三种 = EndNote / 知网 / 万方。它们的**字段名是同一套**，差异在「给了哪些字段」
与「值的写法」上。所以这里按「三家各自的真实形态」造样本，而不是只换编码。

## 另外守四条

1. **GBK 编码**：知网导出的中文 .ris 在中文 Windows 上默认 GBK。
   直接 `decode("utf-8")` 会让标题全变成 `\\ufffd`，而文件本身是好的。
2. **续行**：长摘要折行，续行不以字段标记开头 —— 不拼回去摘要只剩第一行。
3. **缺 `ER`**：EndNote 最后一条常没有 `ER`，「导 10 条只进 9 条」用户要数很久才发现。
4. **BOM**：`utf-8` 会把 BOM 留成 `\\ufeff`，`^TY` 匹配失败 → 整份 0 条。
"""

from __future__ import annotations

import pytest

from app.services.metadata.ris import (
    decode_import_bytes,
    looks_like_ris,
    parse_ris,
)

LIB = "/api/v1/library/documents"
UPLOAD = f"{LIB}/upload"

# ---------------------------------------------------------------------------
# 三家真实形态的样本
# ---------------------------------------------------------------------------

#: EndNote：字段最全（含 `JO` 全名、`SP`/`EP` 分开、`AB` 折行、末条缺 `ER`）
ENDNOTE = """TY  - JOUR
AU  - Smith, John
AU  - Wang, Xiaoming
TI  - Laser powder bed fusion of Cu-Cr alloys for heat exchangers
JO  - Additive Manufacturing
PY  - 2024
VL  - 12
IS  - 3
SP  - 45
EP  - 52
DO  - 10.1016/j.addma.2024.001
KW  - laser powder bed fusion
KW  - Cu-Cr
AB  - This study investigated the microstructure evolution
  of Cu-Cr alloys fabricated by laser powder bed fusion.
  Relative density reached 99.2 percent.
ER  - 

TY  - JOUR
AU  - Chen, Li
TI  - Porosity formation in LPBF of aluminium alloys
JO  - Materials & Design
PY  - 2023
VL  - 228
SP  - 111834
DO  - 10.1016/j.matdes.2023.111834
ER  - 

TY  - JOUR
AU  - Zhao, Min
TI  - Residual stress control in additive manufacturing
JO  - Journal of Materials Processing Technology
PY  - 2022
VL  - 305
SP  - 117
EP  - 129
DO  - 10.1016/j.jmatprotec.2022.117
ER  - 
"""

#: 知网：`T2` 是刊名、`DA` 是日期、`K1` 是关键词、字段更少
CNKI = """TY  - JOUR
AU  - 张三
AU  - 李四
TI  - 激光选区熔化致密度研究
T2  - 材料工程
PY  - 2024
VL  - 52
IS  - 6
SP  - 101
EP  - 108
DO  - 10.11868/j.issn.1001-4381.2024.000101
K1  - 增材制造
K1  - 致密度
AB  - 研究了激光功率与扫描速度对致密度的影响。
ER  
"""

#: 万方：`JF` 是刊名、期号写 `IS`、页码挤在 `SP`、年份带日期后缀
WANFANG = """TY  - JOUR
AU  - 王五
AU  - 赵六
TI  - 增材制造工艺窗口的确定方法
JF  - 中国激光
PY  - 2023/08/15
VL  - 50
IS  - 16
SP  - 1602301
DO  - 10.3788/CJL2023.1602301
AB  - 提出了基于能量密度的工艺窗口确定方法。
ER  - 
"""


# ---------------------------------------------------------------------------
# 纯解析
# ---------------------------------------------------------------------------


class TestEndNote:
    def test_three_entries(self):
        items = parse_ris(ENDNOTE)
        assert len(items) == 3

    def test_fields_mapped(self):
        first = parse_ris(ENDNOTE)[0]
        assert first.title == "Laser powder bed fusion of Cu-Cr alloys for heat exchangers"
        # "Last, First" → "First Last"（与 BibTeX 同一口径，见 `split_authors`）
        assert first.authors == ["John Smith", "Xiaoming Wang"]
        assert first.year == 2024
        assert first.venue == "Additive Manufacturing"
        assert (first.volume, first.issue, first.pages) == ("12", "3", "45-52")
        assert first.doi == "10.1016/j.addma.2024.001"
        assert first.keywords == ["laser powder bed fusion", "Cu-Cr"]

    def test_continuation_line_merged(self):
        """折行的摘要必须拼回一行 —— 只留第一行等于丢了大半。"""
        abstract = parse_ris(ENDNOTE)[0].abstract or ""
        assert "microstructure evolution" in abstract
        assert "Relative density reached 99.2 percent" in abstract

    def test_missing_er_still_parsed(self):
        """末条缺 `ER` 也要收进来（EndNote 常这样）。"""
        items = parse_ris(ENDNOTE)
        assert items[-1].title == "Residual stress control in additive manufacturing"

    def test_page_range_from_sp_ep(self):
        assert parse_ris(ENDNOTE)[2].pages == "117-129"


class TestCnki:
    def test_three_fields_from_cnki(self):
        first = parse_ris(CNKI)[0]
        assert first.title == "激光选区熔化致密度研究"
        assert first.authors == ["张三", "李四"]
        assert first.venue == "材料工程"  # 从 T2 取
        assert (first.volume, first.issue, first.pages) == ("52", "6", "101-108")
        assert first.keywords == ["增材制造", "致密度"]

    def test_er_without_trailing_space(self):
        """知网的行尾是 `ER  `（两个空格、没有短横线）。"""
        assert len(parse_ris(CNKI)) == 1


class TestWanfang:
    def test_date_with_slash(self):
        """`PY  - 2023/08/15` 要取到 2023，不能是 None 或 2308。"""
        assert parse_ris(WANFANG)[0].year == 2023

    def test_single_sp_is_whole_range(self):
        """万方把整段页码写进 `SP`，这时不该拼出 `1602301-`。"""
        assert parse_ris(WANFANG)[0].pages == "1602301"

    def test_jf_as_venue(self):
        assert parse_ris(WANFANG)[0].venue == "中国激光"


class TestEncoding:
    def test_gbk_bytes(self):
        """知网导出的 GBK 文件：直接 utf-8 解会把标题变成替换字符。"""
        raw = CNKI.encode("gbk")
        text = decode_import_bytes(raw)
        assert "激光选区熔化致密度研究" in text
        assert "\ufffd" not in text

    def test_utf8_bom(self):
        """带 BOM 的 UTF-8：不吃掉 BOM 的话 `^TY` 匹配不上，整份 0 条。"""
        raw = b"\xef\xbb\xbf" + WANFANG.encode("utf-8")
        text = decode_import_bytes(raw)
        assert not text.startswith("\ufeff")
        assert len(parse_ris(text)) == 1

    def test_plain_utf8(self):
        assert "激光选区熔化" in decode_import_bytes(CNKI.encode("utf-8"))

    def test_broken_bytes_do_not_raise(self):
        """坏文件也要能读出一部分，而不是整份拒绝。"""
        mixed = CNKI.encode("gbk") + b"\xff\xfe\x00"
        text = decode_import_bytes(mixed)
        assert "激光选区熔化" in text


class TestSniff:
    def test_ris_detected(self):
        assert looks_like_ris(ENDNOTE) is True
        assert looks_like_ris(CNKI) is True

    def test_bibtex_not_confused(self):
        assert looks_like_ris("@article{a, title={x}, year={2024}}") is False

    def test_empty(self):
        assert looks_like_ris("") is False


class TestEdge:
    def test_record_without_title_skipped(self):
        """没有标题的条目（笔记 / 附件）跳过，而不是让整份解析失败。"""
        text = """TY  - NOTE
TI  - 
AB  - 一条笔记
ER  - 

TY  - JOUR
TI  - 有标题的
PY  - 2024
ER  - 
"""
        items = parse_ris(text)
        assert len(items) == 1
        assert items[0].title == "有标题的"

    def test_y1_fallback(self):
        text = "TY  - JOUR\nTI  - x\nY1  - 2021\nER  - \n"
        assert parse_ris(text)[0].year == 2021

    def test_bogus_year_dropped(self):
        """`9999` 这种占位值不能进库，否则「按年份排序」它永远在最前。"""
        text = "TY  - JOUR\nTI  - x\nPY  - 9999\nER  - \n"
        assert parse_ris(text)[0].year is None

    def test_jo_preferred_over_abbreviation(self):
        """`JO` 全名优先于 `JA` / `T2` 缩写：GB/T 7714 要全名。"""
        text = """TY  - JOUR
TI  - x
T2  - J. Mater.
JA  - J Mater
JO  - Journal of Materials Science
ER  - 
"""
        assert parse_ris(text)[0].venue == "Journal of Materials Science"

    def test_two_records_without_er_between(self):
        """两条之间没有 `ER`（有的导出器会漏）：不能把两条并成一条。"""
        text = """TY  - JOUR
TI  - 第一条
PY  - 2020
TY  - JOUR
TI  - 第二条
PY  - 2021
ER  - 
"""
        items = parse_ris(text)
        assert [item.title for item in items] == ["第一条", "第二条"]


# ---------------------------------------------------------------------------
# 走接口
# ---------------------------------------------------------------------------


def _upload(client, headers, name: str, content: bytes):
    return client.post(
        UPLOAD,
        headers=headers,
        files={"file": (name, content, "application/x-research-info-systems")},
        data={"visibility": "private", "tags": "ris测试"},
    )


class TestUpload:
    def test_ris_file_imports_three(self, client, make_user, bearer):
        user = make_user(email="b37-endnote@imut.edu.cn")
        resp = _upload(client, bearer(user), "refs.ris", ENDNOTE.encode("utf-8"))
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert len(body["created"]) == 3
        # 来源渠道记 ris（与 bibtex 分开，审计与统计要能回答「这批哪来的」）
        assert {item["source_type"] for item in body["created"]} == {"ris"}
        assert {item["source"] for item in body["created"]} == {"ris"}

    def test_gbk_ris_imports(self, client, make_user, bearer):
        """**核心场景**：知网导出的 GBK .ris 直接上传，标题必须完好。"""
        user = make_user(email="b37-gbk@imut.edu.cn")
        resp = _upload(client, bearer(user), "cnki.ris", CNKI.encode("gbk"))
        assert resp.status_code == 201, resp.text
        created = resp.json()["created"][0]
        assert created["title"] == "激光选区熔化致密度研究"
        assert created["authors"] == ["张三", "李四"]
        assert created["venue"] == "材料工程"
        # 卷期页 + DOI 全进对（这是计划表的判据）
        assert (created["volume"], created["issue"], created["pages"]) == ("52", "6", "101-108")
        assert created["doi"] == "10.11868/j.issn.1001-4381.2024.000101"

    def test_ris_saved_as_txt_still_detected(self, client, make_user, bearer):
        """用户把 .ris 存成 .txt 很常见：按内容而不是后缀判断格式。"""
        user = make_user(email="b37-txt@imut.edu.cn")
        resp = _upload(client, bearer(user), "refs.txt", WANFANG.encode("utf-8"))
        assert resp.status_code == 201, resp.text
        assert len(resp.json()["created"]) == 1
        assert resp.json()["created"][0]["source_type"] == "ris"

    def test_bibtex_still_works(self, client, make_user, bearer):
        """加 RIS 不能把 BibTeX 挤掉：两者共存按内容分派。"""
        user = make_user(email="b37-bib@imut.edu.cn")
        bib = "@article{a2024, title={激光熔覆层裂纹控制研究}, author={Wang, Wu}, journal={表面技术}, year={2024}}"
        resp = _upload(client, bearer(user), "refs.bib", bib.encode("utf-8"))
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert len(body["created"]) == 1
        assert body["created"][0]["source_type"] == "bibtex"

    def test_unparsable_ris_422_with_format_name(self, client, make_user, bearer):
        """报错要写明是哪种格式解析失败 —— 只说「解析不出条目」用户不知道该改什么。"""
        user = make_user(email="b37-bad@imut.edu.cn")
        broken = "TY  - JOUR\nAU  - 无标题的人\nPY  - 2024\nER  - \n"
        resp = _upload(client, bearer(user), "broken.ris", broken.encode("utf-8"))
        assert resp.status_code == 422
        assert "RIS" in resp.json()["message"]

    def test_dedup_across_formats(self, client, make_user, bearer):
        """同一篇先按 BibTeX 导、再按 RIS 导：判重必须命中（DOI 相同）。"""
        user = make_user(email="b37-dedup@imut.edu.cn")
        headers = bearer(user)
        bib = """@article{a2024, title={Laser powder bed fusion of Cu-Cr alloys for heat exchangers},
  author={Smith, John}, journal={Additive Manufacturing}, year={2024},
  doi={10.1016/j.addma.2024.001}}"""
        assert _upload(client, headers, "a.bib", bib.encode("utf-8")).status_code == 201

        # ENDNOTE 的第一条是同一篇（同 DOI）
        resp = _upload(client, headers, "b.ris", ENDNOTE.encode("utf-8"))
        assert resp.status_code == 201, resp.text
        body = resp.json()
        titles = [item["title"] for item in body["created"]]
        assert "Laser powder bed fusion of Cu-Cr alloys for heat exchangers" not in titles, (
            f"同 DOI 的文献被重复导入了：{titles}"
        )
        assert any(item["reason"] == "doi" for item in body["duplicates"])
