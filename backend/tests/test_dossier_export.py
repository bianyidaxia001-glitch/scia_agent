"""阅读材料包导出（C3）的测试。

## 重心：三条"错了看不出来"的正确性约束

1. **摘录只导自己的** —— 导出别人的读书笔记不会报错，只会多几段文字，
   而那几段文字看起来和正常的没区别。这条必须用"另一个人的同名摘录"来钉。
2. **否定语义不能导反** —— `negated=True`（原文「未见裂纹」）如果只渲染术语，
   导出件就写成「裂纹」。**少导是缺失，导反是伪造结论。**
3. **空内容不产空壳** —— 只有标题的 .docx 会被当成"导出成功但内容丢了"。

## 为什么纯函数部分和接口部分分开测

`to_markdown` / `defect_text` / `citation_text` 是纯函数，能直接断言**文本内容**；
接口层只断言状态码、响应头、以及"两份格式的内容一致"。
把完整文本写进接口测试会让它在改一个标点时就红。
"""

from __future__ import annotations

import uuid
from datetime import datetime

import pytest

from app.models.user import UserRole
from app.services import dossier_export as svc
from app.services.dossier_export import (
    EVIDENCE_KIND_LABEL,
    MAX_DOCUMENTS,
    DossierEntry,
    DossierOptions,
    author_text,
    citation_text,
    defect_text,
    ensure_not_empty,
    safe_filename,
    to_docx,
    to_markdown,
)

EXPORT = "/api/v1/library/export/dossier"


# ---------------- 造数据 ----------------


def _doc_model(
    *,
    title: str = "激光熔覆工艺参数优化",
    authors: list | None = None,
    year: int | None = 2024,
    venue: str | None = "Materials & Design",
    doi: str | None = "10.1016/j.matdes.2024.001",
    abstract: str | None = "这是一段摘要。",
    tags: list | None = None,
    doc_id: uuid.UUID | None = None,
):
    """构造一个"像 Document"的对象。

    用 SimpleNamespace 而不是真打库：`to_markdown` / `to_docx` 只读属性，
    不需要 session。这样纯函数测试不依赖 fixture，跑得更快也更稳。
    """

    class _Doc:
        pass

    doc = _Doc()
    doc.id = doc_id or uuid.uuid4()
    doc.title = title
    doc.authors = authors if authors is not None else ["张三", "李四"]
    doc.year = year
    doc.venue = venue
    doc.doi = doi
    doc.abstract = abstract
    doc.tags = tags if tags is not None else []
    return doc


def _note(*, title: str | None, content: str, citations: list | None = None):
    class _Note:
        pass

    note = _Note()
    note.id = uuid.uuid4()
    note.title = title
    note.content = content
    note.citations = citations or []
    note.created_at = datetime(2026, 1, 1)
    return note


def _defect(*, canonical: str, negated: bool = False, kind: str = "observed", confidence: float = 0.82, sentence: str | None = None):
    class _Defect:
        pass

    row = _Defect()
    row.id = uuid.uuid4()
    row.canonical = canonical
    row.raw_term = canonical
    row.negated = negated
    row.evidence_kind = kind
    row.confidence = confidence
    row.sentence = sentence
    row.char_start = 0
    return row


# ---------------- 纯函数：领域标注（最危险的一处） ----------------


class TestDefectText:
    def test_正常观察到(self):
        text = defect_text(_defect(canonical="裂纹"))
        assert text == "裂纹（本文观察到，置信度 0.82）"

    def test_否定必须写出来_否则意思正好相反(self):
        """原文「未见明显裂纹」= 没发现裂纹。导出成「裂纹」是伪造结论。"""
        text = defect_text(_defect(canonical="裂纹", negated=True))
        assert text.startswith("未见裂纹")
        # 不能说「裂纹（本文观察到…」——那是肯定式。
        # 注意不能断言"不含『裂纹（』"，因为「未见裂纹（」里同样有这四个字符。
        assert not text.startswith("裂纹"), "否定项被渲染成了肯定"

    def test_引用他人报告与本文观察必须分开(self):
        observed = defect_text(_defect(canonical="裂纹", kind="observed"))
        reported = defect_text(_defect(canonical="裂纹", kind="reported"))
        assert observed != reported
        assert "本文观察到" in observed
        assert "引用他人报告" in reported

    def test_报告存在争议单独一档(self):
        """suppressed 是"有研究报了但被后续否定"，与 observed 证据强度不同。"""
        assert EVIDENCE_KIND_LABEL["suppressed"] == "报告存在争议"
        assert "报告存在争议" in defect_text(_defect(canonical="气孔", kind="suppressed"))

    def test_未知来源原样显示而不是丢掉(self):
        # 后端加了新的 evidence_kind 而这里没同步时，宁可显示原始值也不要吞掉
        assert "brand_new" in defect_text(_defect(canonical="裂纹", kind="brand_new"))

    def test_置信度两位小数_不做假精度(self):
        text = defect_text(_defect(canonical="裂纹", confidence=0.8234567))
        assert "0.82" in text
        assert "0.8234" not in text

    def test_术语为空时用原始词兜底(self):
        class _Empty:
            canonical = ""
            raw_term = "微裂纹"
            negated = False
            evidence_kind = "observed"
            confidence = 0.5

        assert "微裂纹" in defect_text(_Empty())


# ---------------- 纯函数：引用快照 ----------------


class TestCitationText:
    def test_文献来源带书名号与年份和段号(self):
        text = citation_text({"origin": "library", "title": "某论文", "year": 2024, "chunk_index": 12})
        assert "《某论文》" in text
        assert "2024" in text
        assert "第 12 段" in text

    def test_网页来源带链接(self):
        text = citation_text({"origin": "web", "title": "某网页", "url": "https://example.com"})
        assert text.startswith("网页：")
        assert "https://example.com" in text

    def test_附件来源不提期刊(self):
        text = citation_text({"origin": "attachment", "title": "补充材料.pdf", "chunk_index": 3})
        assert "会话附件" in text
        assert "《" not in text

    def test_缺origin时按文献处理_旧快照没有这个键(self):
        text = citation_text({"title": "老数据"})
        assert "《老数据》" in text

    def test_全空快照也不抛错_按文献兜底(self):
        # 没有 origin 就按 library 处理（旧快照没这个键）
        assert citation_text({}) == "《未命名来源》"

    def test_标题缺失时给兜底而不是空字符串(self):
        assert "未命名来源" in citation_text({"origin": "library"})


# ---------------- 纯函数：作者与文件名 ----------------


class TestAuthorText:
    def test_三位以内列全(self):
        assert author_text(["甲", "乙", "丙"]) == "甲、乙、丙"

    def test_超过三位用等收尾_避免书目行占两行(self):
        assert author_text(["甲", "乙", "丙", "丁"]) == "甲、乙、丙 等"

    def test_空列表返回空串(self):
        assert author_text([]) == ""
        assert author_text(None) == ""

    def test_过滤空白项(self):
        assert author_text(["甲", "  ", "乙"]) == "甲、乙"


class TestSafeFilename:
    def test_去掉Windows非法字符(self):
        name = safe_filename('a/b\\c:d*e?f"g<h>i|j', "md")
        assert not any(ch in name for ch in '\\/:*?"<>|')

    def test_空标题给兜底名(self):
        assert safe_filename("", "md").startswith("阅读材料包")

    def test_带日期与扩展名(self):
        name = safe_filename("测试", "docx")
        assert name.endswith(".docx")
        assert len(name.split("_")[-1]) >= 10  # 20260101.docx


# ---------------- 纯函数：Markdown 渲染 ----------------


def _entries(**kwargs) -> list[DossierEntry]:
    doc = _doc_model(**kwargs)
    return [
        DossierEntry(
            document=doc,
            notes=[_note(title="关键结论", content="致密度随能量密度先升后降。")],
            defects=[_defect(canonical="气孔", sentence="试样内部存在少量气孔")],
        )
    ]


class TestToMarkdown:
    def test_有标题与统计行(self):
        text = to_markdown(_entries(), title="我的材料包", options=DossierOptions())
        assert text.startswith("# 我的材料包")
        assert "共 1 篇文献，1 条摘录，1 条领域标注。" in text

    def test_统计行不报零项_否则读起来像什么都没导出(self):
        """勾了摘要、但没有摘录和标注时，不能写「0 条摘录，0 条领域标注」。

        真实场景：用户选了 3 篇、勾了摘要，导出件里三篇摘要都在，
        而顶部写「0 条摘录」会让他以为导错了。
        """
        text = to_markdown(
            _entries(), title="t", options=DossierOptions(include_abstracts=True)
        )
        assert "0 条摘录" not in text
        assert "0 条领域标注" not in text
        assert "其中 1 篇含摘要" in text

    def test_关掉摘录后统计行也不数它(self):
        text = to_markdown(
            _entries(), title="t", options=DossierOptions(include_notes=False)
        )
        assert "1 条摘录" not in text
        assert "1 条领域标注" in text

    def test_文献标题作为二级标题(self):
        text = to_markdown(_entries(), title="t", options=DossierOptions())
        assert "## 1. 激光熔覆工艺参数优化" in text

    def test_书目行含作者年份期刊DOI(self):
        text = to_markdown(_entries(), title="t", options=DossierOptions())
        assert "张三、李四" in text
        assert "2024" in text
        assert "Materials & Design" in text
        assert "DOI: 10.1016/j.matdes.2024.001" in text

    def test_摘要默认不导(self):
        text = to_markdown(_entries(), title="t", options=DossierOptions())
        assert "这是一段摘要" not in text

    def test_勾选后摘要出现(self):
        text = to_markdown(
            _entries(), title="t", options=DossierOptions(include_abstracts=True)
        )
        assert "这是一段摘要" in text

    def test_摘录正文与依据都在(self):
        doc = _doc_model()
        entry = DossierEntry(
            document=doc,
            notes=[
                _note(
                    title="关键结论",
                    content="致密度先升后降。",
                    citations=[{"origin": "library", "title": "某论文", "year": 2024, "chunk_index": 5}],
                )
            ],
        )
        text = to_markdown([entry], title="t", options=DossierOptions())
        assert "### 关键结论" in text
        assert "致密度先升后降。" in text
        assert "依据：" in text
        assert "第 5 段" in text

    def test_摘录无标题时自动编号(self):
        doc = _doc_model()
        entry = DossierEntry(document=doc, notes=[_note(title=None, content="内容")])
        text = to_markdown([entry], title="t", options=DossierOptions())
        assert "### 摘录 1" in text

    def test_超长摘录被截断并标注(self):
        doc = _doc_model()
        entry = DossierEntry(document=doc, notes=[_note(title="长", content="字" * 5000)])
        text = to_markdown([entry], title="t", options=DossierOptions())
        assert "已截断" in text
        # 正文不许原样 5000 字全进
        assert len(text) < 5000

    def test_领域标注带原句(self):
        text = to_markdown(_entries(), title="t", options=DossierOptions())
        assert "气孔（本文观察到" in text
        assert "试样内部存在少量气孔" in text

    def test_什么都没写时明确说一句_不静默留白(self):
        doc = _doc_model()
        entry = DossierEntry(document=doc, notes=[], defects=[])
        text = to_markdown([entry], title="t", options=DossierOptions())
        assert "这篇还没有摘录或标注" in text

    def test_标签会导出(self):
        text = to_markdown(_entries(tags=["激光", "致密度"]), title="t", options=DossierOptions())
        assert "标签：激光、致密度" in text

    def test_多篇按传入顺序编号(self):
        first = DossierEntry(document=_doc_model(title="甲"))
        second = DossierEntry(document=_doc_model(title="乙"))
        text = to_markdown([first, second], title="t", options=DossierOptions())
        assert text.index("## 1. 甲") < text.index("## 2. 乙")


# ---------------- 纯函数：Word 渲染 ----------------


class TestToDocx:
    def test_产出合法docx(self):
        payload = to_docx(_entries(), title="材料包", options=DossierOptions())
        assert payload[:2] == b"PK", "docx 是 zip，必须以 PK 开头"
        assert len(payload) > 5000

    def test_内容能被读回_不是空壳(self):
        from docx import Document as DocxDocument
        import io

        payload = to_docx(_entries(), title="材料包", options=DossierOptions())
        document = DocxDocument(io.BytesIO(payload))
        full = "\n".join(p.text for p in document.paragraphs)
        assert "激光熔覆工艺参数优化" in full
        assert "致密度随能量密度先升后降。" in full
        assert "气孔（本文观察到" in full

    def test_与markdown内容一致_两个渲染器不能漂移(self):
        """同一份 entries 渲染两次，关键事实两边都要有。"""
        entries = _entries()
        options = DossierOptions(include_abstracts=True)
        md = to_markdown(entries, title="t", options=options)
        payload = to_docx(entries, title="t", options=options)

        import io

        from docx import Document as DocxDocument

        document = DocxDocument(io.BytesIO(payload))
        docx_text = "\n".join(p.text for p in document.paragraphs)
        # 只比"事实性内容"，不比排版：两份格式的标题层级、缩进本来就不同
        for fact in ("气孔", "致密度随能量密度先升后降。", "本文观察到"):
            assert fact in md, f"Markdown 缺 {fact}"
            assert fact in docx_text, f"Word 缺 {fact}"


# ---------------- 空内容守卫 ----------------


class TestEnsureNotEmpty:
    def test_全空抛错(self):
        from app.core.errors import ApiError

        entry = DossierEntry(document=_doc_model(abstract=None))
        with pytest.raises(ApiError) as exc:
            ensure_not_empty([entry], DossierOptions())
        assert exc.value.code == "DOSSIER_EMPTY"

    def test_有摘要且勾了导摘要就不算空(self):
        entry = DossierEntry(document=_doc_model(abstract="有摘要"))
        ensure_not_empty([entry], DossierOptions(include_abstracts=True))

    def test_没勾导摘要时摘要不算内容(self):
        from app.core.errors import ApiError

        entry = DossierEntry(document=_doc_model(abstract="有摘要"))
        with pytest.raises(ApiError):
            ensure_not_empty([entry], DossierOptions(include_abstracts=False))

    def test_有摘录就不算空(self):
        entry = DossierEntry(document=_doc_model(abstract=None), notes=[_note(title=None, content="x")])
        ensure_not_empty([entry], DossierOptions())

    def test_有标注就不算空(self):
        entry = DossierEntry(
            document=_doc_model(abstract=None), defects=[_defect(canonical="气孔")]
        )
        ensure_not_empty([entry], DossierOptions())

    def test_空列表抛错(self):
        from app.core.errors import ApiError

        with pytest.raises(ApiError):
            ensure_not_empty([], DossierOptions())


# ---------------- 接口层 ----------------


def _make_document(db, owner, *, title="激光熔覆工艺参数优化", abstract=None):
    from app.models.document import Document
    from app.services.metadata.dedup import build_dedup_key, title_key

    doc = Document(
        title=title,
        year=2024,
        venue="Materials & Design",
        doi=None,
        abstract=abstract,
        authors=["张三"],
        source_type="manual",
        dedup_key=build_dedup_key(doi=None, title=title, year=2024),
        title_key=title_key(title),
        owner_id=owner.id,
        created_at=datetime(2026, 1, 1),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _make_note(db, owner, document, *, content="致密度先升后降。", title="关键结论", citations=None):
    from app.models.note import DocumentNote

    row = DocumentNote(
        owner_id=owner.id,
        document_id=document.id,
        content=content,
        title=title,
        citations=citations or [],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _make_defect(db, document, *, canonical="气孔", negated=False, kind="observed"):
    from app.models.domain import DefectAnnotation

    row = DefectAnnotation(
        document_id=document.id,
        canonical=canonical,
        raw_term=canonical,
        category="缺陷",
        negated=negated,
        evidence_kind=kind,
        confidence=0.82,
        char_start=0,
        char_end=2,
        sentence="试样内部存在少量气孔",
        ext_version="v1",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_export_requires_login(client):
    assert client.post(EXPORT, json={"document_ids": [str(uuid.uuid4())]}).status_code in (401, 403)


def test_export_markdown(client, make_user, bearer, db):
    user = make_user(email="ce1@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc)

    resp = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown", "title": "我的材料包"},
        headers=bearer(user),
    )

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/markdown")
    assert "filename*=UTF-8''" in resp.headers["content-disposition"]
    body = resp.text
    assert "# 我的材料包" in body
    assert "激光熔覆工艺参数优化" in body
    assert "致密度先升后降。" in body


def test_export_docx(client, make_user, bearer, db):
    user = make_user(email="ce2@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc)

    resp = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "docx"},
        headers=bearer(user),
    )

    assert resp.status_code == 200, resp.text
    assert resp.content[:2] == b"PK"
    assert "wordprocessingml" in resp.headers["content-type"]


def test_export_include_notes_false_omits_notes(client, make_user, bearer, db):
    """关掉「摘录」后，导出件里既没有摘录正文，统计行也不数它。

    ## 为什么这条是接口测试而不是渲染测试

    "要不要导摘录"这个决定发生在 `collect()`（它决定去不去查库），
    不在渲染器。给渲染器传一份"有摘录数据但选项说不要"的 entries
    是不存在的状态 —— 在那里断言等于测一个不可能发生的场景。

    真正要防的是：统计行说「1 条摘录」而正文里没有（读者会去正文里找）。
    """
    user = make_user(email="ce13@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc, content="不该出现的摘录正文")
    _make_defect(db, doc, canonical="气孔")

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown", "include_notes": False},
        headers=bearer(user),
    ).text

    assert "不该出现的摘录正文" not in body
    # 统计行只报非零项：关掉摘录后它不该出现"条摘录"这个说法
    assert "条摘录" not in body, "统计行必须与实际渲染一致"
    assert "气孔" in body, "标注仍应导出（只关了摘录）"


def test_export_include_defects_false_omits_defects(client, make_user, bearer, db):
    user = make_user(email="ce14@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc, content="摘录正文")
    _make_defect(db, doc, canonical="气孔")

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown", "include_defects": False},
        headers=bearer(user),
    ).text

    assert "### 领域标注" not in body
    assert "条领域标注" not in body
    assert "摘录正文" in body, "摘录仍应导出（只关了标注）"


def test_export_only_own_notes(client, make_user, bearer, db):
    """别人的摘录绝不能出现在我的材料包里。

    这条不会报错 —— 多出来的几段文字看起来和正常内容一样。所以必须断言
    "不出现"，而不是"能导出"。
    """
    me = make_user(email="ce3a@imut.edu.cn")
    other = make_user(email="ce3b@imut.edu.cn")
    doc = _make_document(db, me, title="团队共享文献")
    doc.visibility = "team"
    db.commit()
    _make_note(db, me, doc, content="我的笔记内容", title="我的")
    _make_note(db, other, doc, content="别人的笔记内容", title="别人的")

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown"},
        headers=bearer(me),
    ).text

    assert "我的笔记内容" in body
    assert "别人的笔记内容" not in body, "导出件里出现了另一个人的读书笔记"


def test_export_negated_defect_keeps_negation(client, make_user, bearer, db):
    """端到端：否定标注不能导成肯定。"""
    user = make_user(email="ce4@imut.edu.cn")
    doc = _make_document(db, user)
    _make_defect(db, doc, canonical="裂纹", negated=True)

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown"},
        headers=bearer(user),
    ).text

    assert "未见裂纹" in body
    assert "\n- 裂纹（" not in body, "否定项被渲染成肯定"


def test_export_rejects_empty_dossier(client, make_user, bearer, db):
    """没有任何摘录/标注时明确 400，不给一个只有标题的空文件。"""
    user = make_user(email="ce5@imut.edu.cn")
    doc = _make_document(db, user, abstract=None)

    resp = client.post(
        EXPORT, json={"document_ids": [str(doc.id)]}, headers=bearer(user)
    )

    assert resp.status_code == 400
    assert resp.json()["code"] == "DOSSIER_EMPTY"
    assert "摘要" in resp.json()["message"], "错误文案要给出下一步（勾摘要或写摘录）"


def test_export_abstract_flag_allows_empty_notes(client, make_user, bearer, db):
    user = make_user(email="ce6@imut.edu.cn")
    doc = _make_document(db, user, abstract="这是摘要正文")

    resp = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "include_abstracts": True},
        headers=bearer(user),
    )

    assert resp.status_code == 200
    assert "这是摘要正文" in resp.text


def test_export_rejects_invisible_document(client, make_user, bearer, db):
    """别人的私有文献：整批失败，且不点名是哪一篇（防枚举）。"""
    me = make_user(email="ce7a@imut.edu.cn")
    other = make_user(email="ce7b@imut.edu.cn")
    mine = _make_document(db, me, title="我的")
    _make_note(db, me, mine)
    theirs = _make_document(db, other, title="他的", abstract=None)
    theirs.visibility = "private"
    db.commit()

    resp = client.post(
        EXPORT,
        json={"document_ids": [str(mine.id), str(theirs.id)]},
        headers=bearer(me),
    )

    assert resp.status_code == 404
    body = resp.text
    assert "他的" not in body, "报错文案不能泄露那篇文献的标题"
    assert str(theirs.id) not in body


def test_export_too_many_documents(client, make_user, bearer, db):
    user = make_user(email="ce8@imut.edu.cn")
    ids = [str(uuid.uuid4()) for _ in range(MAX_DOCUMENTS + 1)]

    resp = client.post(EXPORT, json={"document_ids": ids}, headers=bearer(user))

    # schema 的 max_length 会先拦下来（422）；服务层再拦一次（也是 422）
    assert resp.status_code == 422


def test_export_unknown_format_rejected(client, make_user, bearer, db):
    user = make_user(email="ce9@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc, content="x")

    resp = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "pdf"},
        headers=bearer(user),
    )

    assert resp.status_code == 422, "不认识的格式不能静默降级成 markdown"


def test_export_dedupes_repeated_ids(client, make_user, bearer, db):
    """同一个 id 传两次只导一篇（分页勾选会重复带上）。"""
    user = make_user(email="ce10@imut.edu.cn")
    doc = _make_document(db, user, title="唯一一篇")
    _make_note(db, user, doc)

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id), str(doc.id)], "format": "markdown"},
        headers=bearer(user),
    ).text

    assert body.count("## 1. 唯一一篇") == 1
    assert "## 2." not in body


def test_export_admin_does_not_leak_other_notes(client, make_user, bearer, db):
    """admin 能导出别人的文献，但**不能**导出别人的摘录 —— 那是另一个人的读书笔记。"""
    admin = make_user(email="ce11admin@imut.edu.cn", role=UserRole.admin)
    owner = make_user(email="ce11owner@imut.edu.cn")
    doc = _make_document(db, owner, title="成员的文献")
    _make_note(db, owner, doc, content="成员自己的读书笔记")
    _make_defect(db, doc, canonical="气孔")

    body = client.post(
        EXPORT,
        json={"document_ids": [str(doc.id)], "format": "markdown"},
        headers=bearer(admin),
    ).text

    assert "成员的文献" in body, "文献本身 admin 可见，应该导出"
    assert "成员自己的读书笔记" not in body, "admin 不该拿到别人的摘录"


def test_export_writes_audit(client, make_user, bearer, db):
    from app.models.audit import AuditAction, AuditLog
    from sqlalchemy import select

    user = make_user(email="ce12@imut.edu.cn")
    doc = _make_document(db, user)
    _make_note(db, user, doc)

    client.post(EXPORT, json={"document_ids": [str(doc.id)]}, headers=bearer(user))

    rows = db.scalars(
        select(AuditLog).where(AuditLog.action == AuditAction.document_export.value)
    ).all()
    assert len(rows) == 1
    # 审计里不能出现正文 —— 与"导师视图只给统计不给正文"同一口径
    assert "致密度" not in str(rows[0].detail)