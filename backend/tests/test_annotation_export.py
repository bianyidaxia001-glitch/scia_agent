"""标注导出（B3-16）。

## 判据（计划表原文）

「导出文件含页码/原文/备注；存笔记后关联文献」

## 这里为什么两类用例都要有

- **纯函数用例**管格式：页码分组、原文引用块、备注、占位文案、超长截断。
  这些在浏览器里只能靠肉眼看几十行 Markdown，断言不了。
- **接口用例**管链路：文件头（中文文件名、`attachment`）、只导出自己的、
  不可见 404、一条都没有 422、存笔记真的挂在文献下（`document_id`）、
  超长时笔记里写明丢了几条。

## 刻意不测的

不测「下载对话框弹出来」——那是浏览器行为，归 `_verify-b3-16.mjs`。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select

from app.models.annotation import DocumentAnnotation
from app.models.audit import AuditLog
from app.models.document import Document, DocumentSource, DocumentVisibility
from app.models.note import DocumentNote
from app.services import annotation_export

LIB = "/api/v1/library"

FIXED_NOW = datetime(2026, 12, 5, 13, 52)


def _doc(db, user, *, title="激光选区熔化的缺陷研究", visibility=DocumentVisibility.private.value):
    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        owner_id=user.id,
        source_type=DocumentSource.manual.value,
        visibility=visibility,
        dedup_key=f"k-{uuid.uuid4()}",
        title_key=f"t-{uuid.uuid4()}",
        tags=[],
    )
    db.add(doc)
    db.commit()
    return doc


def _anno(page=1, kind="highlight", color="yellow", text="原文一句", comment=None):
    """内存里的标注对象（不落库）：渲染只看这几个字段。"""
    return DocumentAnnotation(
        document_id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        page=page,
        kind=kind,
        color=color,
        rects=[{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.02}],
        text=text,
        comment=comment,
    )


def _body(**overrides) -> dict:
    payload = {
        "page": 1,
        "kind": "highlight",
        "color": "yellow",
        "rects": [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.02}],
        "text": "被划线的原文",
        "comment": "这里是我的想法",
    }
    payload.update(overrides)
    return payload


class TestMarkdown:
    def test_contains_page_text_and_comment(self, db, make_user):
        user = make_user(email="b316-md@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc,
            [
                _anno(page=1, text="第一页的原文", comment="第一页的备注"),
                _anno(page=3, kind="underline", color="green", text="第三页的原文"),
            ],
            generated_at=FIXED_NOW,
        )

        assert "## 第 1 页" in markdown
        assert "## 第 3 页" in markdown
        assert "> 第一页的原文" in markdown
        assert "**备注**：第一页的备注" in markdown
        assert "### 1. 高亮（黄）" in markdown
        assert "### 2. 下划线（绿）" in markdown
        # 页码是二级、每条是三级：导进 Obsidian 后目录先按页分组
        assert markdown.index("## 第 1 页") < markdown.index("## 第 3 页")
        assert "2026-12-05 13:52" in markdown

    def test_header_counts_annotations_and_pages(self, db, make_user):
        user = make_user(email="b316-count@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc,
            [_anno(page=1), _anno(page=1), _anno(page=4)],
            generated_at=FIXED_NOW,
        )
        assert "- 标注：3 条，涉及 2 页" in markdown

    def test_input_order_does_not_matter(self, db, make_user):
        """从别的查询拿到乱序也按页导出 —— 文件顺序是格式的一部分。"""
        user = make_user(email="b316-order@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc,
            [_anno(page=9, text="后面"), _anno(page=2, text="前面")],
            generated_at=FIXED_NOW,
        )
        assert markdown.index("## 第 2 页") < markdown.index("## 第 9 页")
        # 编号跟着页码顺序走，不是跟着入参顺序
        assert "### 1." in markdown.split("## 第 2 页")[1].split("## 第 9 页")[0]

    def test_same_page_has_one_page_heading(self, db, make_user):
        user = make_user(email="b316-group@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc, [_anno(page=2), _anno(page=2), _anno(page=2)], generated_at=FIXED_NOW
        )
        assert markdown.count("## 第 2 页") == 1
        assert markdown.count("### ") == 3

    def test_multiline_text_is_blockquoted_per_line(self, db, make_user):
        """多行原文逐行加 `>`，否则第二行会跳出版心、看着像备注。"""
        user = make_user(email="b316-multi@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc, [_anno(text="第一行\n第二行")], generated_at=FIXED_NOW
        )
        assert "> 第一行\n> 第二行" in markdown

    def test_area_without_text_says_so(self, db, make_user):
        user = make_user(email="b316-area@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc,
            [_anno(kind="area", color="blue", text=None, comment="框的是图 3")],
            generated_at=FIXED_NOW,
        )
        assert "_（区域框选，没有选中文字）_" in markdown
        assert "**备注**：框的是图 3" in markdown

    def test_note_kind_body_is_comment(self, db, make_user):
        """便签的正文就是备注：不要再补一行「没有记录原文」的占位。"""
        user = make_user(email="b316-note@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(
            doc,
            [_anno(kind="note", text=None, comment="这张图单位要核对")],
            generated_at=FIXED_NOW,
        )
        assert "这张图单位要核对" in markdown
        assert "没有记录原文" not in markdown

    def test_empty_list_still_renders_header(self, db, make_user):
        """兜底：接口层会挡 0 条，纯函数不该抛。"""
        user = make_user(email="b316-empty@imut.edu.cn")
        doc = _doc(db, user)
        markdown = annotation_export.build_markdown(doc, [], generated_at=FIXED_NOW)
        assert "- 标注：0 条，涉及 0 页" in markdown

    def test_filename_sanitizes_and_clips(self, db, make_user):
        user = make_user(email="b316-name@imut.edu.cn")
        doc = _doc(db, user, title='A/B 对比: "选区" 与 <熔化>? ' + "长" * 100)
        filename = annotation_export.export_filename(doc, now=FIXED_NOW)

        assert filename.endswith("-标注-20261205.md")
        assert "/" not in filename
        # Windows 非法字符一个都不能留
        for ch in ':*?"<>|\\':
            assert ch not in filename
        assert len(filename) <= 60 + len("-标注-20261205.md")

    def test_note_title_uses_document_name(self, db, make_user):
        user = make_user(email="b316-title@imut.edu.cn")
        doc = _doc(db, user, title="某篇文献")
        assert annotation_export.note_title(doc) == "标注汇总 · 某篇文献"


class TestClamp:
    def test_short_content_is_untouched(self, db, make_user):
        user = make_user(email="b316-clamp-a@imut.edu.cn")
        doc = _doc(db, user)
        digest = annotation_export.render(doc, [_anno()], generated_at=FIXED_NOW)
        content, included = annotation_export.clamp_for_note(digest)

        assert content == digest.text
        assert included == 1

    def test_drops_whole_annotations_and_says_how_many(self, db, make_user):
        """超 2 万字时按**整条**丢，并在文末写明丢了几条。"""
        user = make_user(email="b316-clamp-b@imut.edu.cn")
        doc = _doc(db, user)
        rows = [
            _anno(page=index + 1, text=f"第{index + 1}条 " + "原" * 1000)
            for index in range(40)
        ]
        digest = annotation_export.render(doc, rows, generated_at=FIXED_NOW)
        assert len(digest.text) > annotation_export.MAX_NOTE_CHARS

        content, included = annotation_export.clamp_for_note(digest)

        assert len(content) <= annotation_export.MAX_NOTE_CHARS
        assert 0 < included < 40
        assert f"只收录了前 {included} 条标注（共 40 条）" in content
        # 丢的是整条：最后一条被保留的原文完整，下一条一个字都不出现
        assert f"第{included}条" in content
        assert f"第{included + 1}条" not in content
        # 引号闭环：不出现「半个引用块」
        assert content.count("> 第") == included

    def test_single_huge_annotation_still_fits(self, db, make_user):
        """单条就超限的极端情况：返回内容仍要 ≤ 上限，不能交给接口去 413。"""
        user = make_user(email="b316-clamp-c@imut.edu.cn")
        doc = _doc(db, user)
        digest = annotation_export.render(
            doc, [_anno(text="原" * 19000), _anno(page=2, text="第二条")], generated_at=FIXED_NOW
        )
        content, included = annotation_export.clamp_for_note(digest, limit=1000)

        assert len(content) <= 1000
        assert included == 0
        assert "未收录标注正文（共 2 条）" in content


class TestExportApi:
    def test_returns_markdown_attachment(self, client, db, make_user, bearer):
        user = make_user(email="b316-api-a@imut.edu.cn")
        doc = _doc(db, user, title="中文标题的文献")
        for body in (
            _body(page=1, text="第一页的原文", comment="第一页的备注"),
            _body(page=2, kind="underline", text="第二页的原文", comment=None),
        ):
            assert client.post(
                f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=body
            ).status_code == 201

        resp = client.get(f"{LIB}/documents/{doc.id}/annotations/export", headers=bearer(user))

        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/markdown")
        disposition = resp.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "filename*=UTF-8''" in disposition
        assert "%E4%B8%AD%E6%96%87" in disposition  # 「中文」的 URL 编码

        text = resp.text
        assert "## 第 1 页" in text and "## 第 2 页" in text
        assert "> 第一页的原文" in text
        assert "**备注**：第一页的备注" in text

    def test_no_annotations_is_422(self, client, db, make_user, bearer):
        user = make_user(email="b316-api-b@imut.edu.cn")
        doc = _doc(db, user)
        resp = client.get(f"{LIB}/documents/{doc.id}/annotations/export", headers=bearer(user))
        assert resp.status_code == 422
        assert resp.json()["code"] == "NO_ANNOTATIONS"

    def test_only_my_annotations_exported(self, client, db, make_user, bearer):
        """同组可见的文献上，别人划的线不进我的文件。"""
        owner = make_user(email="b316-api-c1@imut.edu.cn")
        mate = make_user(email="b316-api-c2@imut.edu.cn")
        doc = _doc(db, owner, visibility=DocumentVisibility.team.value)

        client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(owner),
            json=_body(text="我的划线"),
        )
        client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(mate),
            json=_body(text="别人的划线"),
        )

        text = client.get(
            f"{LIB}/documents/{doc.id}/annotations/export", headers=bearer(owner)
        ).text
        assert "我的划线" in text
        assert "别人的划线" not in text
        assert "- 标注：1 条" in text

    def test_invisible_document_is_404(self, client, db, make_user, bearer):
        owner = make_user(email="b316-api-d1@imut.edu.cn")
        other = make_user(email="b316-api-d2@imut.edu.cn")
        doc = _doc(db, owner)
        resp = client.get(f"{LIB}/documents/{doc.id}/annotations/export", headers=bearer(other))
        assert resp.status_code == 404


class TestSaveAsNote:
    def test_note_is_linked_to_document(self, client, db, make_user, bearer):
        user = make_user(email="b316-note-a@imut.edu.cn")
        doc = _doc(db, user, title="要存档的文献")
        client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(text="原文一句", comment="备注一句"),
        )

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations/to-note", headers=bearer(user)
        )

        assert resp.status_code == 201, resp.text
        result = resp.json()
        assert result["total"] == 1
        assert result["included"] == 1
        assert result["truncated"] is False
        note = result["note"]
        assert note["document_id"] == str(doc.id)
        assert note["title"] == "标注汇总 · 要存档的文献"
        assert "## 第 1 页" in note["content"]
        assert "> 原文一句" in note["content"]
        assert "**备注**：备注一句" in note["content"]
        # 跨页汇总没有唯一段落号：不伪装成阅读摘录（否则「我的痕迹」会指错段）
        assert note["paragraph_index"] is None

        # 真的挂在文献下，能从笔记列表里取回
        listed = client.get(f"{LIB}/documents/{doc.id}/notes", headers=bearer(user)).json()
        assert [row["id"] for row in listed] == [note["id"]]
        assert db.get(DocumentNote, uuid.UUID(note["id"])) is not None

    def test_no_annotations_is_422(self, client, db, make_user, bearer):
        user = make_user(email="b316-note-b@imut.edu.cn")
        doc = _doc(db, user)
        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations/to-note", headers=bearer(user)
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "NO_ANNOTATIONS"

    def test_truncation_reported_to_caller(self, client, db, make_user, bearer):
        """三条 8000 字的标注超过 2 万字：响应要说清只收了几条。"""
        user = make_user(email="b316-note-c@imut.edu.cn")
        doc = _doc(db, user)
        for index in range(3):
            # 7900 字：贴着 MAX_TEXT=8000 的上限但不越界（越界是 422，与本用例无关）
            body = _body(text=f"第{index + 1}段 " + "原" * 7900, comment=None, page=index + 1)
            assert client.post(
                f"{LIB}/documents/{doc.id}/annotations", headers=bearer(user), json=body
            ).status_code == 201

        resp = client.post(
            f"{LIB}/documents/{doc.id}/annotations/to-note", headers=bearer(user)
        )
        assert resp.status_code == 201, resp.text
        result = resp.json()
        assert result["truncated"] is True
        assert result["total"] == 3
        assert result["included"] == 2
        content = result["note"]["content"]
        assert len(content) <= annotation_export.MAX_NOTE_CHARS
        assert "只收录了前 2 条标注（共 3 条）" in content
        assert "第3段" not in content

    def test_audit_written_for_both_actions(self, client, db, make_user, bearer):
        user = make_user(email="b316-audit@imut.edu.cn")
        doc = _doc(db, user)
        client.post(
            f"{LIB}/documents/{doc.id}/annotations",
            headers=bearer(user),
            json=_body(),
        )
        client.get(f"{LIB}/documents/{doc.id}/annotations/export", headers=bearer(user))
        client.post(f"{LIB}/documents/{doc.id}/annotations/to-note", headers=bearer(user))

        actions = set(
            db.scalars(
                select(AuditLog.action).where(
                    AuditLog.action.in_(
                        [
                            "document.annotation.export",
                            "document.annotation.to_note",
                        ]
                    )
                )
            ).all()
        )
        assert actions == {"document.annotation.export", "document.annotation.to_note"}
