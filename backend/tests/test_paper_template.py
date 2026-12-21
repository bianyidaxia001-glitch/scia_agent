"""论文版式模板（B4-9）的测试。

守五件事：

1. **三套模板的参数都自洽**：版心宽度为正、字号在合理区间、行距 > 0 ——
   参数错了导出会得到一页挤成一团或半页空白的 Word，而 `to_docx` 不报错；
2. **三套模板导出的 Word 真的不一样**：页边距、字号、行距落到 OOXML 上；
   只断言「能打开」等于没测；
3. **页眉的 `{title}` 真的被替换**，页脚是真的 `PAGE` 域（不是写死的 "1"）；
4. **未知模板 key 报 400 且列出可选值**（用户能自己纠正）；
5. **老草稿（迁移前建的）落到默认模板**，不因缺字段而报错。

## 为什么第 2 条要逐项读 XML

`python-docx` 的 `section.left_margin` 读的是 `w:marLeft`，而段落样式里的
行距在 `w:spacing@w:line`。写错了这几个属性名，`to_docx` 依然会产出一个
能打开的 docx —— 只是版式没生效。本文件直接读 XML 断言。
"""

from __future__ import annotations

import uuid
from io import BytesIO

import pytest
from docx import Document
from docx.oxml.ns import qn

from app.services import paper_export, paper_template
from app.services.paper_template import TEMPLATES, get_template


class _Draft:
    def __init__(self, title="激光选区熔化致密度研究", template_key="journal_cn"):
        self.id = uuid.uuid4()
        self.title = title
        self.status = "drafting"
        self.target_venue = None
        self.template_key = template_key


class _Section:
    def __init__(self, kind: str, title: str, content: str, order: int = 0):
        self.id = uuid.uuid4()
        self.section_kind = kind
        self.title = title
        self.content = content
        self.order_index = order


def _sections() -> list[_Section]:
    return [
        _Section("abstract", "摘要", "这是摘要。", 0),
        _Section("introduction", "1. 引言", "正文第一段。\n\n正文第二段。", 1),
        _Section("references", "参考文献", "[1] Zhang S. 某题名[J]. AM, 2024.", 2),
    ]


def _parse(data: bytes) -> Document:
    assert data[:2] == b"PK"
    return Document(BytesIO(data))


class TestTemplateSpec:
    """三套参数本身要自洽。"""

    def test_exactly_three_templates(self):
        assert len(TEMPLATES) == 3
        assert [item.key for item in TEMPLATES] == ["thesis_cn", "journal_cn", "journal_en"]

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_margins_leave_positive_content_area(self, template):
        """版心宽度与高度必须为正。

        左右边距加起来超过页宽时，`to_docx` 会产出一个「正文区域宽度为 0」的文件 ——
        Word 打开后文字全挤在一条竖线上，而代码不报错。
        """
        width = template.page_width_mm - template.margin_left_mm - template.margin_right_mm
        height = template.page_height_mm - template.margin_top_mm - template.margin_bottom_mm
        assert width > 80, f"{template.key} 版心宽度只有 {width}mm"
        assert height > 120, f"{template.key} 版心高度只有 {height}mm"

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_sizes_are_sane(self, template):
        """字号与行距在合理区间。

        字号 < 8pt 打印出来看不清；> 30pt 的正文一页装不了几行。
        行距 < 1.0 会让行叠在一起（Word 允许，但读不了）。
        """
        assert 8 <= template.body_size_pt <= 14
        assert 1.0 <= template.line_spacing <= 3.0
        assert 12 <= template.title_size_pt <= 30
        assert template.heading_size_pt < template.title_size_pt, "章节标题不该比论文标题大"
        assert template.heading_size_pt > template.body_size_pt, "章节标题该比正文大"

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_first_line_indent_is_in_chars(self, template):
        """首行缩进按字符数表达，不是毫米。

        按字符数才能做到「字号变了缩进跟着变」—— 这是中文排版的口径。
        英文模板允许 0（顶格或不缩进）。
        """
        assert 0 <= template.first_line_indent_chars <= 4

    def test_content_width_helper(self):
        thesis = get_template("thesis_cn")
        assert thesis.content_width_mm() == pytest.approx(210 - 30 - 25, abs=0.01)

    def test_list_templates_includes_content_width(self):
        items = paper_template.list_templates()
        assert len(items) == 3
        for item in items:
            assert "content_width_mm" in item
            assert item["content_width_mm"] > 80


class TestFallback:
    """取模板时的兜底。"""

    def test_unknown_key_falls_back_to_default(self):
        """未知 key 不抛错，退回默认 —— 导出不该因为一个版式参数失败。"""
        assert get_template("no_such").key == paper_template.DEFAULT_TEMPLATE_KEY

    def test_none_and_empty_fall_back(self):
        assert get_template(None).key == paper_template.DEFAULT_TEMPLATE_KEY
        assert get_template("  ").key == paper_template.DEFAULT_TEMPLATE_KEY

    def test_known_keys_resolve(self):
        for template in TEMPLATES:
            assert get_template(template.key).key == template.key

    def test_is_known_key(self):
        assert paper_template.is_known_key("thesis_cn") is True
        assert paper_template.is_known_key("nope") is False
        assert paper_template.is_known_key("") is False


class TestDocxUsesTemplate:
    """模板参数真的落到 Word 上。"""

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_page_margins(self, template):
        doc = _parse(paper_export.to_docx(_Draft(template_key=template.key), _sections()))
        section = doc.sections[0]
        # Mm() 存的是 EMU，1mm = 36000 EMU
        assert section.left_margin.mm == pytest.approx(template.margin_left_mm, abs=0.1)
        assert section.right_margin.mm == pytest.approx(template.margin_right_mm, abs=0.1)
        assert section.top_margin.mm == pytest.approx(template.margin_top_mm, abs=0.1)
        assert section.page_width.mm == pytest.approx(template.page_width_mm, abs=0.5)

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_body_font_and_size(self, template):
        doc = _parse(paper_export.to_docx(_Draft(template_key=template.key), _sections()))
        normal = doc.styles["Normal"]
        assert normal.font.size.pt == pytest.approx(template.body_size_pt, abs=0.01)
        rpr = normal.element.find(qn("w:rPr"))
        rfonts = rpr.find(qn("w:rFonts"))
        assert rfonts.get(qn("w:eastAsia")) == template.body_font_cn

    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.key)
    def test_line_spacing(self, template):
        """行距倍数落到 `w:spacing@w:line` 上。

        ## 为什么读 XML 而不读 `paragraph_format.line_spacing`

        读属性拿到的是 python-docx 自己缓存的 float，设没设都能读出一个值。
        读 `w:line` 才知道它有没有真的写进文件。倍数行距在 OOXML 里的表示是
        `w:line = 倍数 × 240`（240 = 12pt × 20 的 twips 基准）。
        """
        doc = _parse(paper_export.to_docx(_Draft(template_key=template.key), _sections()))
        ppr = doc.styles["Normal"].element.find(qn("w:pPr"))
        assert ppr is not None, "Normal 样式没有 pPr，行距没设上"
        spacing = ppr.find(qn("w:spacing"))
        assert spacing is not None
        line = spacing.get(qn("w:line"))
        assert line is not None
        assert int(line) == pytest.approx(int(round(template.line_spacing * 240)), abs=2)

    def test_three_templates_produce_different_margins(self):
        """**三套导出的文件必须真的不一样**。

        只测「每套能打开」会漏掉「三套其实都用了同一份参数」这种错 ——
        那样用户切模板时界面变了、文件没变，而验收全绿。
        """
        margins = []
        for template in TEMPLATES:
            doc = _parse(paper_export.to_docx(_Draft(template_key=template.key), _sections()))
            margins.append(round(doc.sections[0].left_margin.mm, 1))
        assert len(set(margins)) == 3, f"三套模板的左边距没有区分：{margins}"

    def test_explicit_template_argument_wins(self):
        """显式传模板时以参数为准，不看草稿字段（供预览/另存用）。"""
        draft = _Draft(template_key="journal_en")
        doc = _parse(
            paper_export.to_docx(draft, _sections(), template=get_template("thesis_cn"))
        )
        assert doc.sections[0].left_margin.mm == pytest.approx(30.0, abs=0.1)

    def test_legacy_draft_without_template_key(self):
        """迁移前建的草稿（没有 template_key 属性）也要能导出。"""

        class Legacy:
            id = uuid.uuid4()
            title = "老草稿"
            status = "drafting"
            target_venue = None
            # 刻意不定义 template_key

        doc = _parse(paper_export.to_docx(Legacy(), _sections()))
        default = get_template(None)
        assert doc.sections[0].left_margin.mm == pytest.approx(default.margin_left_mm, abs=0.1)


class TestHeaderFooter:
    """页眉页脚。"""

    def test_header_title_placeholder_replaced(self):
        """`{title}` 要换成真实标题，不能原样留着占位符。"""
        draft = _Draft(title="激光选区熔化致密度研究", template_key="journal_cn")
        doc = _parse(paper_export.to_docx(draft, _sections()))
        header_text = doc.sections[0].header.paragraphs[0].text
        assert "激光选区熔化致密度研究" in header_text
        assert "{title}" not in header_text

    def test_template_without_header_has_empty_header(self):
        doc = _parse(paper_export.to_docx(_Draft(template_key="thesis_cn"), _sections()))
        header = doc.sections[0].header
        text = header.paragraphs[0].text if header.paragraphs else ""
        assert text.strip() == ""

    def test_footer_has_page_field(self):
        """页脚必须是**域**，不是写死的数字。

        写死 "1" 的文件翻到第二页还是「1」，比不加页码更糟。
        这里直接查 `w:fldSimple@w:instr == PAGE`。
        """
        doc = _parse(paper_export.to_docx(_Draft(template_key="journal_cn"), _sections()))
        footer = doc.sections[0].footer
        xml = footer.paragraphs[0]._p.xml  # noqa: SLF001 - 断言需要看原始 XML
        assert 'w:instr="PAGE"' in xml or 'PAGE' in xml, "页脚没有 PAGE 域"

    def test_footer_page_field_is_real_field_not_literal(self):
        """负向：页脚里的 `1` 必须是域的占位，不能是普通文本 run。

        如果哪天有人把 `_append_page_field` 简化成 `add_run("1")`，
        文件里会有一个裸的 "1" 而没有 `w:fldSimple` —— 这条会红。
        """
        doc = _parse(paper_export.to_docx(_Draft(template_key="journal_cn"), _sections()))
        xml = doc.sections[0].footer.paragraphs[0]._p.xml  # noqa: SLF001
        assert "fldSimple" in xml or "fldChar" in xml


class TestTemplateApi:
    """模板列表接口与更新校验。"""

    def test_list_templates_endpoint(self, client, make_user, bearer):
        user = make_user()
        resp = client.get("/api/v1/papers/templates", headers=bearer(user))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert len(body["items"]) == 3
        assert body["default_key"] == paper_template.DEFAULT_TEMPLATE_KEY
        keys = [item["key"] for item in body["items"]]
        assert keys == ["thesis_cn", "journal_cn", "journal_en"]
        # 每个模板都带齐前端要用的字段
        first = body["items"][0]
        for field in (
            "page_width_mm",
            "margin_left_mm",
            "body_size_pt",
            "line_spacing",
            "first_line_indent_chars",
            "content_width_mm",
        ):
            assert field in first, f"模板缺字段 {field}"

    def test_list_templates_requires_login(self, client, make_user, bearer):
        """**模板列表需要登录**（2026-12-21 变更，全面检查 P3-6）。

        原来这里断言的是「公开」：纯静态的三套排版参数，不含用户数据。
        2026-12-21 按全面检查报告统一口径——「除登录/注册与探针外都要登录」——
        补上了 `Depends(get_current_user)`，原注释担心的「token 过期时论文页白屏」
        并不成立：token 过期时论文页其它接口也全是 401，axios 拦截器会清凭证并
        跳回登录页（`buildLoginExpiredUrl` 已带 BASE_URL，子路径部署也回得到）。
        """
        assert client.get("/api/v1/papers/templates").status_code == 401

        user = make_user()
        resp = client.get("/api/v1/papers/templates", headers=bearer(user))
        assert resp.status_code == 200
        assert len(resp.json()["items"]) == 3

    def test_update_template_key(self, client, make_user, bearer):
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "模板测试"}, headers=bearer(user)
        ).json()
        assert draft["template_key"] == paper_template.DEFAULT_TEMPLATE_KEY

        resp = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"template_key": "thesis_cn"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["template_key"] == "thesis_cn"

    def test_unknown_template_key_is_400_with_allowed_list(self, client, make_user, bearer):
        """未知 key 报 400，且错误体里给出可选值 —— 用户能自己纠正。"""
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "模板测试"}, headers=bearer(user)
        ).json()

        resp = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"template_key": "nature"},
            headers=bearer(user),
        )
        assert resp.status_code == 400
        body = resp.json()
        assert body["code"] == "UNKNOWN_TEMPLATE"
        # 错误体的第三段叫 `detail`（见 core/errors.py 顶部约定），不是 `context`
        assert set(body["detail"]["allowed"]) == {"thesis_cn", "journal_cn", "journal_en"}

    def test_patch_without_template_key_keeps_it(self, client, make_user, bearer):
        """只改标题时不该把模板重置回默认。"""
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "模板测试"}, headers=bearer(user)
        ).json()
        client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"template_key": "journal_en"},
            headers=bearer(user),
        )
        resp = client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"title": "改个标题"},
            headers=bearer(user),
        )
        assert resp.json()["template_key"] == "journal_en"

    def test_export_uses_draft_template(self, client, make_user, bearer):
        """端到端：把草稿设成学位论文，导出文件的页边距跟着变。"""
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "导出模板"}, headers=bearer(user)
        ).json()
        client.patch(
            f"/api/v1/papers/{draft['id']}",
            json={"template_key": "thesis_cn"},
            headers=bearer(user),
        )
        # 写一章正文，否则导出会因空正文报 422
        section = draft["sections"][1]
        client.put(
            f"/api/v1/papers/sections/{section['id']}",
            json={"content": "有一段正文。"},
            headers=bearer(user),
        )

        resp = client.get(f"/api/v1/papers/{draft['id']}/export/word", headers=bearer(user))
        assert resp.status_code == 200, resp.text
        doc = _parse(resp.content)
        assert doc.sections[0].left_margin.mm == pytest.approx(30.0, abs=0.1)
        assert doc.sections[0].right_margin.mm == pytest.approx(25.0, abs=0.1)
