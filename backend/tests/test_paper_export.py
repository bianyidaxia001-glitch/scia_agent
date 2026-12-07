"""论文导出 Word（C05）。

三块重点：

1. 产物是合法 docx（zip 头 + 能被 python-docx 反解）；
2. **字体真的落到 `w:eastAsia` 上** —— 只看 `PK` 头验不出任何字体问题，
   `test_review_export.py` 里那条 `test_docx_is_valid_zip` 就是这种弱断言，
   本文件要更强；
3. 不可用 / 空正文时明确报错，不产空文件。
"""

from __future__ import annotations

import uuid
from io import BytesIO

import pytest
from docx import Document
from docx.oxml.ns import qn
from sqlalchemy import select

from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.services import paper_export


def _font_of(style) -> tuple[str | None, str | None]:
    """取 (西文字体, 东亚字体) 属性值。

    `style.element` 是 `<w:style>`，其子元素 `<w:rPr>` 里放 `<w:rFonts>`。
    直接 `.find()` 而不依赖 `.rPr` 属性，兼容性更好。
    """
    rpr = style.element.find(qn("w:rPr"))
    rfonts = rpr.find(qn("w:rFonts")) if rpr is not None else None
    if rfonts is None:
        return None, None
    return rfonts.get(qn("w:ascii")), rfonts.get(qn("w:eastAsia"))


def _parse(data: bytes):
    assert data[:2] == b"PK", "不是合法 zip（docx 容器）"
    assert len(data) > 5000, "文件太小，可能只写了空文档"
    return Document(BytesIO(data))


class _Draft:
    """`to_docx` 只读 title / status / target_venue。"""

    def __init__(self, title="激光选区熔化致密度研究", venue=None):
        self.id = uuid.uuid4()
        self.title = title
        self.status = "drafting"
        self.target_venue = venue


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
        _Section("conclusion", "5. 结论", "结论如下。", 5),
        _Section("references", "参考文献", "", 6),
    ]


def _sections_with_refs() -> list[_Section]:
    return [
        _Section("introduction", "1. 引言", "引用了 [1] 与 [2]。", 0),
        _Section(
            "references",
            "参考文献",
            "[1] Zhang S. 某题名[J]. AM, 2024.\n[2] Chen W. 另一题名[J]. AM, 2023.",
            6,
        ),
    ]


def _sections_with_empty() -> list[_Section]:
    return [
        _Section("introduction", "1. 引言", "有内容。", 0),
        _Section("conclusion", "5. 结论", "", 5),  # 空章
    ]


class TestDocxFonts:
    """A 方案：正文宋体、标题黑体。"""

    def test_normal_is_songti(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        _, east = _font_of(doc.styles["Normal"])
        assert east == "宋体", "Normal 的中文（eastAsia）字体必须是宋体"
        assert doc.styles["Normal"].font.size.pt == 10.5

    def test_headings_are_heiti(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        for level in (1, 2, 3):
            west, east = _font_of(doc.styles[f"Heading {level}"])
            assert east == "黑体", f"Heading {level} 中文字体不对"
            assert west == "黑体", f"Heading {level} 西文字体也应统一为黑体"

    def test_title_style_is_heiti(self):
        """`add_heading(level=0)` 用的是 `Title` 样式，不在 Heading 1/2/3 里。"""
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        _, east = _font_of(doc.styles["Title"])
        assert east == "黑体"

    def test_heading_color_is_black(self):
        """Word 默认 Heading 是主题蓝，导出后要是黑的。"""
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        color = doc.styles["Heading 1"].font.color
        assert color.rgb is not None and str(color.rgb) == "000000"


class TestDocxContent:
    def test_paragraphs_and_headings_present(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        texts = [p.text for p in doc.paragraphs]
        assert "激光选区熔化致密度研究" in texts  # Title
        assert "1. 引言" in texts
        assert "正文第一段。" in texts
        assert "正文第二段。" in texts  # \n\n 切段

    def test_references_split_by_line(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections_with_refs()))
        texts = [p.text for p in doc.paragraphs]
        assert "[1] Zhang S. 某题名[J]. AM, 2024." in texts
        assert "[2] Chen W. 另一题名[J]. AM, 2023." in texts
        # 两条文献必须在**不同段落**里。按 \n\n 切段的话它们会被合并成一段，
        # 所以这条断言才是「参考文献逐行输出」的真正证据。
        ref_paragraphs = [t for t in texts if t.startswith("[1] ") or t.startswith("[2] ")]
        assert len(ref_paragraphs) == 2

    def test_empty_section_skips_heading(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections_with_empty()))
        texts = [p.text for p in doc.paragraphs]
        assert "有内容。" in texts
        assert "5. 结论" not in texts  # 空章不输出标题

    def test_meta_line_does_not_include_venue(self):
        """**旧测试断言的是要删掉的行为**（B4-13，2026-12-06）。

        原来这里叫 `test_meta_line_includes_venue`，断言「目标期刊出现在
        正文里」—— 那正是 B4-13 要修的东西。留着它会让修复被判成回归。

        计划表原文：「`paper_export.py:112-115` 的『状态：drafting｜目标期刊』
        不能进 Word」。目标期刊属于投稿台账（`submission`），不属于稿子。
        """
        doc = _parse(paper_export.to_docx(_Draft(venue="材料工程"), _sections()))
        texts = [p.text for p in doc.paragraphs]
        assert not any("材料工程" in t for t in texts), "目标期刊不该进正文"


class TestAvailability:
    def test_available_when_docx_installed(self, client, make_user, bearer):
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "x"}, headers=bearer(user)
        ).json()
        resp = client.get(
            f"/api/v1/papers/{draft['id']}/export/availability", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["available"] is True
        assert data["section_count"] == 7  # 6 正文章 + 参考文献章
        assert data["body_chars"] == 0
        assert data["how_to_fix"] == ""

    def test_unavailable_when_import_fails(self, monkeypatch):
        """模拟没装 python-docx。"""
        import builtins

        real_import = builtins.__import__

        def _fake(name, *args, **kwargs):
            if name == "docx":
                raise ImportError("no docx")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _fake)
        available, reason = paper_export.docx_available()
        assert available is False
        assert "python-docx" in reason

    def test_build_docx_raises_503_when_missing(self, monkeypatch, db, make_user):
        user = make_user()
        monkeypatch.setattr(paper_export, "docx_available", lambda: (False, "没装"))
        with pytest.raises(ApiError) as excinfo:
            paper_export.build_docx(db, user, _Draft())
        assert excinfo.value.code == "DOCX_NOT_INSTALLED"
        assert excinfo.value.status_code == 503


class TestExportEndpoint:
    def test_export_returns_docx_with_headers(self, client, make_user, bearer):
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "导出测试"}, headers=bearer(user)
        ).json()
        intro = next(s for s in draft["sections"] if s["section_kind"] == "introduction")
        resp = client.put(
            f"/api/v1/papers/sections/{intro['id']}",
            json={"content": "正文内容。"},
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text

        resp = client.get(
            f"/api/v1/papers/{draft['id']}/export/word", headers=bearer(user)
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert "filename*=UTF-8''" in resp.headers["content-disposition"]
        doc = _parse(resp.content)
        assert any("正文内容。" in p.text for p in doc.paragraphs)

    def test_export_empty_draft_is_rejected(self, client, make_user, bearer):
        """全空时不能产一个空 docx —— 会让人误以为导成功了。"""
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "空"}, headers=bearer(user)
        ).json()
        resp = client.get(
            f"/api/v1/papers/{draft['id']}/export/word", headers=bearer(user)
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "PAPER_EMPTY"

    def test_export_writes_audit(self, client, make_user, bearer, db):
        user = make_user()
        draft = client.post(
            "/api/v1/papers", json={"title": "审计"}, headers=bearer(user)
        ).json()
        intro = next(s for s in draft["sections"] if s["section_kind"] == "introduction")
        client.put(
            f"/api/v1/papers/sections/{intro['id']}",
            json={"content": "有内容。"},
            headers=bearer(user),
        )
        assert client.get(
            f"/api/v1/papers/{draft['id']}/export/word", headers=bearer(user)
        ).status_code == 200

        db.expire_all()
        actions = db.scalars(
            select(AuditLog.action).where(AuditLog.action == "paper.export")
        ).all()
        assert actions, "导出成功必须留一条审计"

    def test_export_other_users_draft_is_404(self, client, make_user, bearer):
        """别人的草稿返回 404 不返回 403，不暴露存在性。"""
        alice = make_user(email="alice@imut.edu.cn")
        bob = make_user(email="bob@imut.edu.cn")
        draft = client.post(
            "/api/v1/papers", json={"title": "Alice 的"}, headers=bearer(alice)
        ).json()

        resp = client.get(
            f"/api/v1/papers/{draft['id']}/export/word", headers=bearer(bob)
        )
        assert resp.status_code == 404

    def test_export_requires_auth(self, client):
        resp = client.get(
            f"/api/v1/papers/{uuid.uuid4()}/export/word"
        )
        assert resp.status_code == 401


class TestNoInternalFields:
    """导出不得包含内部字段（B4-13）。

    ## 为什么这一条必须有测试

    这个文件是**直接发给导师 / 期刊**的。`drafting` 是系统枚举值
    （撰写中 / 内部审阅 / 已投稿 / 归档），读者不知道它是什么，
    只会觉得「这稿子没写完就发给我了」。「目标期刊」写上去则等于
    告诉审稿人「我本来投别家」。

    这两句原来就在标题下面第一行 —— 一旦回归，导师第一眼就看见。
    人工验收靠肉眼扫 Word 很容易漏，所以用测试钉住。
    """

    def test_no_status_line(self):
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
        assert "drafting" not in text, "导出的 Word 里出现了内部状态值 drafting"
        assert "状态：" not in text, "导出的 Word 里出现了「状态：」这一行"

    def test_no_target_venue(self):
        """目标期刊不属于稿子内容，它属于投稿台账。"""
        doc = _parse(paper_export.to_docx(_Draft(venue="管理世界"), _sections()))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
        assert "目标期刊" not in text
        assert "管理世界" not in text

    def test_title_and_body_survive(self):
        """删掉元信息行，标题与正文一个字不能少。"""
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
        assert "激光选区熔化致密度研究" in text
        assert "正文第一段" in text
        assert "正文第二段" in text

    def test_first_paragraph_is_not_meta(self):
        """标题之后的第一段应该是摘要/正文，不是一行元信息。

        比「搜不到某字符串」更本质：即使有人把元信息改个措辞再塞回来
        （比如把「状态」改成「进度」），这条也会红。
        """
        doc = _parse(paper_export.to_docx(_Draft(), _sections()))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        # paragraphs[0] 是标题；下一个非空段不该像元信息
        assert paragraphs[0] == "激光选区熔化致密度研究"
        second = paragraphs[1]
        assert "状态" not in second and "期刊" not in second, f"第二段像元信息：{second}"


class TestStructuredExport:
    """B4-16c：导出时表格 / 插图 / 公式都要真的呈现。

    这一组走**真实接口**而不是只调 `to_docx`：`figure_loader` 要按
    `data-fig-id` 回图库取原图，而「归属校验」只有走 API 才测得到
    —— 单测里传的是个假 loader，验不出「会不会取到别人的图」。
    """

    @staticmethod
    def _png(width: int = 800, height: int = 600) -> bytes:
        from io import BytesIO as _BytesIO

        from PIL import Image

        buffer = _BytesIO()
        Image.new("RGB", (width, height), "#1f4e79").save(buffer, format="PNG")
        return buffer.getvalue()

    @staticmethod
    def _tiny_data_url() -> str:
        """正文里那张「降采样缩略图」（1×1 也行，尺寸会被原图覆盖）。"""
        import base64 as _base64

        from io import BytesIO as _BytesIO

        from PIL import Image

        buffer = _BytesIO()
        Image.new("RGB", (60, 40), "#ffffff").save(buffer, format="PNG")
        return "data:image/png;base64," + _base64.b64encode(buffer.getvalue()).decode()

    def test_export_uses_library_original_not_thumbnail(self, client, make_user, bearer):
        user = make_user()
        auth = bearer(user)
        draft = client.post("/api/v1/papers", json={"title": "原图回取"}, headers=auth).json()
        section = next(s for s in draft["sections"] if s["section_kind"] == "methods")

        figure = client.post(
            "/api/v1/figures",
            headers=auth,
            files={"file": ("chart.png", self._png(800, 600), "image/png")},
            data={"title": "装置图", "source": "chart", "width": "800", "height": "600"},
        )
        assert figure.status_code == 201, figure.text
        figure_id = figure.json()["id"]

        content = (
            f'<img src="{self._tiny_data_url()}" alt="装置" data-fig-id="{figure_id}">'
            "<p>图 1 · 装置示意</p>"
        )
        saved = client.put(
            f"/api/v1/papers/sections/{section['id']}",
            json={"content": content, "expected_revision": section["revision"]},
            headers=auth,
        )
        assert saved.status_code == 200, saved.text

        resp = client.get(f"/api/v1/papers/{draft['id']}/export/word", headers=auth)
        assert resp.status_code == 200, resp.text
        document = _parse(resp.content)
        assert len(document.inline_shapes) == 1
        # 原图 800px @96dpi = 8.33in > 版心 → 按版心宽放（约 6.3in）。
        # 若用的是正文里 60px 的缩略图，宽度只有 0.63in —— 差一个数量级
        assert document.inline_shapes[0].width.inches > 4.0

    def test_other_users_figure_is_not_embedded(self, client, make_user, bearer):
        """别人的图 id 不该被取进来。

        id 在 URL 里出现过，不算秘密 —— 只按 id 取等于把别人的图
        塞进你的论文（图库是按用户隔离的）。
        """
        # 必须给不同邮箱：`make_user` 的默认邮箱是同一个，
        # 建两次会撞唯一约束（而且报出来的是别处的错，很难对上原因）
        owner = make_user(email="owner@imut.edu.cn")
        attacker = make_user(email="other@imut.edu.cn")
        figure = client.post(
            "/api/v1/figures",
            headers=bearer(owner),
            files={"file": ("chart.png", self._png(800, 600), "image/png")},
            data={"title": "别人的图", "source": "chart"},
        )
        assert figure.status_code == 201, figure.text
        figure_id = figure.json()["id"]

        auth = bearer(attacker)
        draft = client.post("/api/v1/papers", json={"title": "误用他人图"}, headers=auth).json()
        section = next(s for s in draft["sections"] if s["section_kind"] == "methods")
        content = (
            f'<img src="{self._tiny_data_url()}" alt="x" data-fig-id="{figure_id}">'
        )
        client.put(
            f"/api/v1/papers/sections/{section['id']}",
            json={"content": content, "expected_revision": section["revision"]},
            headers=auth,
        )
        resp = client.get(f"/api/v1/papers/{draft['id']}/export/word", headers=auth)
        assert resp.status_code == 200
        document = _parse(resp.content)
        assert len(document.inline_shapes) == 1
        # 取不到原图 → 退回正文里那张 60px 的缩略图（0.63in）
        assert document.inline_shapes[0].width.inches < 2.0

    def test_math_report_headers_present(self, client, make_user, bearer):
        """公式降级情况走响应头，前端据此提示。"""
        user = make_user()
        auth = bearer(user)
        draft = client.post("/api/v1/papers", json={"title": "公式头"}, headers=auth).json()
        section = next(s for s in draft["sections"] if s["section_kind"] == "methods")
        client.put(
            f"/api/v1/papers/sections/{section['id']}",
            json={
                "content": "<p>温度 $T > 1500$ K</p><p>$$E = mc^2$$</p>",
                "expected_revision": section["revision"],
            },
            headers=auth,
        )
        resp = client.get(f"/api/v1/papers/{draft['id']}/export/word", headers=auth)
        assert resp.status_code == 200
        # 两个公式都在；总数 = 三档之和
        total = int(resp.headers["x-math-total"])
        assert total == 2
        assert total == (
            int(resp.headers["x-math-omml"])
            + int(resp.headers["x-math-png"])
            + int(resp.headers["x-math-text"])
        )
