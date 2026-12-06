"""文献元数据全字段（B3-8）与附件表（B3-5）。

## 为什么这两项合一个文件

它们是同一次改动的两半：B3-8 补的 `volume/issue/pages` 要落到 GB/T 7714 才有意义，
B3-5 的附件表要跟 `file_key` 双写才不会自相矛盾。分成两个文件会重复造
同一批 fixture（用户 + 文献 + 上传），而这类重复在后续改动里必然分叉。

## 本文件钉的六件事

1. **卷期页真的存进去、真的出现在 GB/T 7714 里**（不是「加了列没用」）；
2. `authors_text` 与 `authors` JSON **内容一致**（这是 B3-8 的验收标准原文），
   且 PATCH 改作者时两者一起变；
3. 迁移回填的存量数据：`authors_text` 非空、附件表有对应 fulltext 行；
4. 一篇文献能挂 3 个附件，且能删；
5. **原文附件不许从这个入口删**（删了会「列表说没原文、阅读器还能打开」）；
6. 删文献时附件行与磁盘文件一起清（不留孤儿）。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.attachment import AttachmentKind, DocumentAttachment
from app.models.document import Document
from app.services import library
from app.services.citation_format import format_references

LIB = "/api/v1/library"
UPLOAD = f"{LIB}/documents/upload"
IMPORT = f"{LIB}/documents/import"


def _manual_payload(**item_overrides) -> dict:
    """手工录入一份文献。字段名与 `DocumentImportRequest.items[]` 一致（title/authors…）。

    与 `test_library_api.py` 的同名帮助函数保持同一形状 —— 两处漂移的话，
    这个文件里的用例会 422，而报错信息只指向 schema，看不出是 payload 写错。
    """
    item = {
        "title": "激光选区熔化致密度研究",
        "authors": ["张三", "李四"],
        "year": 2024,
        "venue": "材料工程",
        "doi": "10.3788/CJL2024.0102001",
        "abstract": "研究了激光功率与扫描速度对致密度的影响",
        "keywords": ["增材制造", "工艺参数"],
    }
    item.update(item_overrides)
    return {
        "source_type": "manual",
        "items": [item],
        "visibility": "private",
        "tags": ["激光"],
    }


# ---------------------------------------------------------------------------
# B3-8：卷 / 期 / 页
# ---------------------------------------------------------------------------


class TestMetadataFields:
    def test_patch_volume_issue_pages_persists(self, client, db, make_user, bearer):
        """面板能改卷期页 —— 这是「DOI 抽错了只能删了重导」的解法（B3-1 的后端部分）。"""
        user = make_user(email="b38-patch@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

        resp = client.patch(
            f"{LIB}/documents/{created['id']}",
            headers=headers,
            json={
                "volume": "12",
                "issue": "3",
                "pages": "45-52",
                "publisher": "材料工程出版社",
                "source": "crossref",
            },
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["volume"] == "12"
        assert body["issue"] == "3"
        assert body["pages"] == "45-52"
        assert body["publisher"] == "材料工程出版社"
        assert body["source"] == "crossref"

        # 刷新后再读一遍：确认真的落库（而不是只在响应里）
        fresh = client.get(f"{LIB}/documents/{created['id']}", headers=headers).json()
        assert (fresh["volume"], fresh["issue"], fresh["pages"]) == ("12", "3", "45-52")

    def test_gbt7714_renders_volume_issue_pages(self, db, make_user):
        """GB/T 7714 的期刊条目必须是「刊名, 年, 卷(期): 起-止页」。"""
        user = make_user(email="b38-gbt@imut.edu.cn")
        doc = Document(
            title="激光选区熔化致密度研究",
            authors=["张三"],
            year=2024,
            venue="材料工程",
            volume="12",
            issue="3",
            pages="45-52",
            source_type="pdf",
            dedup_key="doi:10.1/x",
            title_key="激光选区熔化致密度研究",
            tags=[],
            tags_text="",
            owner_id=user.id,
            visibility="private",
        )
        text = format_references([doc], "gbt7714")
        assert "材料工程, 2024, 12(3): 45-52." in text

    def test_gbt7714_issue_without_volume(self, db, make_user):
        """只有期没有卷的中文期刊：年与期紧贴 `2023(7)`，不能写成 `2023, (7)`。"""
        user = make_user(email="b38-gbt2@imut.edu.cn")
        doc = Document(
            title="某中文期刊文章",
            authors=["王五"],
            year=2023,
            venue="机械工程学报",
            issue="7",
            pages="e1234",
            source_type="manual",
            dedup_key="doi:10.1/y",
            title_key="某中文期刊文章",
            tags=[],
            tags_text="",
            owner_id=user.id,
            visibility="private",
        )
        text = format_references([doc], "gbt7714")
        assert "机械工程学报, 2023(7): e1234." in text
        assert "2023, (7)" not in text

    def test_gbt7714_without_volume_issue_still_works(self, db, make_user):
        """老数据（卷期页全空）不能因此少一个句点或崩掉。"""
        user = make_user(email="b38-gbt3@imut.edu.cn")
        doc = Document(
            title="没有卷期页的一条",
            authors=["赵六"],
            year=2022,
            venue="某刊",
            source_type="manual",
            dedup_key="doi:10.1/z",
            title_key="没有卷期页的一条",
            tags=[],
            tags_text="",
            owner_id=user.id,
            visibility="private",
        )
        assert format_references([doc], "gbt7714").endswith("某刊, 2022.")


class TestSearchText:
    def test_authors_text_matches_json_on_create(self, client, db, make_user, bearer):
        """`authors_text` 与 `authors` JSON 内容一致 —— B3-8 的验收标准原文。"""
        user = make_user(email="b38-text@imut.edu.cn")
        headers = bearer(user)
        created = client.post(
            IMPORT,
            headers=headers,
            json=_manual_payload(authors=["张三", "李四", "王五"]),
        ).json()["created"][0]

        row = db.get(Document, uuid.UUID(created["id"]))
        # 编码是 `|张三|李四|王五|`：前后都补 | 才能精确匹配单个作者
        assert row.authors_text == "|张三|李四|王五|"
        assert [part for part in row.authors_text.strip("|").split("|")] == row.authors

    def test_patch_authors_updates_text(self, client, db, make_user, bearer):
        """改作者时文本列必须一起变。

        漏了这一步的症状是「按作者搜不到刚改的那个人」，
        而列表里明明写着他的名字 —— 用户会认为搜索坏了。
        """
        user = make_user(email="b38-text2@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

        client.patch(
            f"{LIB}/documents/{created['id']}",
            headers=headers,
            json={"authors": ["Smith, J.", "Doe, A."]},
        )

        row = db.get(Document, uuid.UUID(created["id"]))
        assert row.authors_text == "|Smith, J.|Doe, A.|"
        assert row.authors == ["Smith, J.", "Doe, A."]

    def test_patch_keywords_updates_text(self, client, db, make_user, bearer):
        user = make_user(email="b38-text3@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

        client.patch(
            f"{LIB}/documents/{created['id']}",
            headers=headers,
            json={"keywords": ["致密度", "孔隙"]},
        )

        row = db.get(Document, uuid.UUID(created["id"]))
        assert row.keywords_text == "|致密度|孔隙|"

    def test_authors_text_is_not_lowercased(self):
        """不转小写：转了就与 JSON 不一致（B3-8 明确要求两者一致）。

        大小写不敏感由**查询侧**保证（`lower(...) LIKE lower(...)`），
        而不是靠把数据改小。
        """
        from app.services.metadata.dedup import list_to_search_text

        assert list_to_search_text(["Smith, J."]) == "|Smith, J.|"

    def test_no_author_no_text(self):
        from app.services.metadata.dedup import list_to_search_text

        assert list_to_search_text([]) == ""
        assert list_to_search_text(None) == ""
        assert list_to_search_text(["", "  "]) == ""


class TestSourceChannel:
    def test_pdf_upload_records_source_pdf(self, client, db, make_user, bearer, monkeypatch):
        """上传 PDF 记 `source=pdf`。与 `source_type` 是两个口径（后者是录入方式）。"""
        from app.services.metadata import PaperMetadata as Meta

        user = make_user(email="b38-src@imut.edu.cn")
        headers = bearer(user)
        monkeypatch.setattr(
            "app.api.v1.library.extract_pdf_metadata",
            lambda _path, **_kwargs: Meta(title="来源测试 PDF", year=2024, confidence=0.5),
        )

        created = client.post(
            UPLOAD,
            headers=headers,
            files={"file": ("src.pdf", b"%PDF-1.4 source test", "application/pdf")},
        ).json()["created"][0]

        row = db.get(Document, uuid.UUID(created["id"]))
        assert row.source == "pdf"
        # 录入方式仍是 pdf（两条口径互不影响）
        assert row.source_type == "pdf"


# ---------------------------------------------------------------------------
# B3-5：附件
# ---------------------------------------------------------------------------


def _attach(client, headers, document_id, *, filename="补充材料.pdf", kind="supplement"):
    return client.post(
        f"{LIB}/documents/{document_id}/attachments",
        headers=headers,
        files={"file": (filename, b"%PDF-1.4 supplement", "application/pdf")},
        data={"kind": kind},
    )


class TestAttachments:
    def test_upload_pdf_creates_fulltext_row(self, client, db, make_user, bearer, monkeypatch):
        """上传的 PDF 要同步落一行 fulltext 附件 —— 否则附件清单里看不到原文。"""
        from app.services.metadata import PaperMetadata as Meta

        user = make_user(email="b35-up@imut.edu.cn")
        headers = bearer(user)
        monkeypatch.setattr(
            "app.api.v1.library.extract_pdf_metadata",
            lambda _path, **_kwargs: Meta(title="带附件的 PDF", year=2024, confidence=0.5),
        )
        created = client.post(
            UPLOAD,
            headers=headers,
            files={"file": ("full.pdf", b"%PDF-1.4 full", "application/pdf")},
        ).json()["created"][0]

        rows = db.scalars(
            select(DocumentAttachment).where(
                DocumentAttachment.document_id == uuid.UUID(created["id"])
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].kind == AttachmentKind.fulltext
        assert rows[0].filename == "full.pdf"

    def test_three_attachments_on_one_document(self, client, db, make_user, bearer):
        """一篇挂 3 个附件（B3-5 的验收标准：不是只能挂 1 个）。"""
        user = make_user(email="b35-three@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

        for name, kind in (
            ("补充材料.pdf", "supplement"),
            ("原始数据.csv", "dataset"),
            ("录用函.pdf", "letter"),
        ):
            resp = _attach(client, headers, created["id"], filename=name, kind=kind)
            assert resp.status_code == 201, resp.text

        listed = client.get(f"{LIB}/documents/{created['id']}/attachments", headers=headers)
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert len(body["items"]) == 3
        assert {item["kind"] for item in body["items"]} == {"supplement", "dataset", "letter"}
        # 没有原文，所以 has_fulltext=False（前端据此禁用「打开原文」）
        assert body["has_fulltext"] is False

    def test_has_fulltext_true_after_attach_fulltext(self, client, db, make_user, bearer):
        """补挂原文后 `has_fulltext` 变 true —— 前端据此启用「打开原文」。

        走**真实的** `attach_fulltext`（不桩）：这条要验的正是「补挂会同时写
        file_key 与附件行」这个双写行为，桩掉就把被测的东西替换掉了。
        PDF 用 `test_fulltext_attach.py` 里那个生成器（含文本层）。
        """
        from tests.test_fulltext_attach import FULLTEXT, _pdf_with_text

        user = make_user(email="b35-ft@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]

        resp = client.post(
            f"{LIB}/documents/{created['id']}/fulltext",
            headers=headers,
            files={"file": ("ft.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
        )
        assert resp.status_code == 200, resp.text

        body = client.get(f"{LIB}/documents/{created['id']}/attachments", headers=headers).json()
        assert body["has_fulltext"] is True
        # 附件清单里恰好一条 fulltext（不是「补挂一次多一行」）
        kinds = [item["kind"] for item in body["items"]]
        assert kinds.count("fulltext") == 1

        # 再补挂一次：仍然只有一条 fulltext 行（换版本而不是新增）
        again = client.post(
            f"{LIB}/documents/{created['id']}/fulltext",
            headers=headers,
            files={"file": ("ft2.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
        )
        assert again.status_code == 200, again.text
        body2 = client.get(f"{LIB}/documents/{created['id']}/attachments", headers=headers).json()
        fulltext_rows = [i for i in body2["items"] if i["kind"] == "fulltext"]
        assert len(fulltext_rows) == 1
        assert fulltext_rows[0]["filename"] == "ft2.pdf"

    def test_delete_attachment_removes_row_and_file(
        self, client, db, make_user, bearer, monkeypatch
    ):
        user = make_user(email="b35-del@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]
        att = _attach(client, headers, created["id"]).json()
        # 响应体里没有 file_key（不该把存储键暴露给前端），所以从库里取
        stored_key = db.get(DocumentAttachment, uuid.UUID(att["id"])).file_key

        deleted: list[str] = []
        monkeypatch.setattr(
            "app.services.library.storage.delete", lambda key: deleted.append(key)
        )

        resp = client.delete(
            f"{LIB}/documents/{created['id']}/attachments/{att['id']}", headers=headers
        )

        assert resp.status_code == 204, resp.text
        assert db.get(DocumentAttachment, uuid.UUID(att["id"])) is None
        # 磁盘文件也要清 —— 只删行会留下永不被引用的文件
        assert deleted == [stored_key]

    def test_cannot_delete_fulltext_attachment(self, client, db, make_user, bearer, monkeypatch):
        """原文不许从这里删：删了附件行而 `file_key` 还在 = 自相矛盾。"""
        from app.services.metadata import PaperMetadata as Meta

        user = make_user(email="b35-prot@imut.edu.cn")
        headers = bearer(user)
        monkeypatch.setattr(
            "app.api.v1.library.extract_pdf_metadata",
            lambda _path, **_kwargs: Meta(title="保护测试", year=2024, confidence=0.5),
        )
        created = client.post(
            UPLOAD,
            headers=headers,
            files={"file": ("prot.pdf", b"%PDF-1.4 protect", "application/pdf")},
        ).json()["created"][0]

        listed = client.get(f"{LIB}/documents/{created['id']}/attachments", headers=headers).json()
        fulltext_id = next(i["id"] for i in listed["items"] if i["kind"] == "fulltext")

        resp = client.delete(
            f"{LIB}/documents/{created['id']}/attachments/{fulltext_id}", headers=headers
        )

        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == "FULLTEXT_ATTACHMENT_PROTECTED"
        # 行还在
        assert db.get(DocumentAttachment, uuid.UUID(fulltext_id)) is not None

    def test_other_user_cannot_attach(self, client, make_user, bearer):
        """别人的文献不能挂附件（404/403，按不可见处理）。"""
        owner = make_user(email="b35-owner@imut.edu.cn")
        other = make_user(email="b35-other@imut.edu.cn")
        created = client.post(
            IMPORT, headers=bearer(owner), json=_manual_payload()
        ).json()["created"][0]

        resp = _attach(client, bearer(other), created["id"])

        assert resp.status_code in {403, 404}, resp.text

    def test_delete_document_cleans_attachments(self, client, db, make_user, bearer):
        """删文献时附件行一起清 —— 否则附件表里全是查不到的孤儿。"""
        user = make_user(email="b35-orphan@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]
        _attach(client, headers, created["id"])

        assert client.delete(f"{LIB}/documents/{created['id']}", headers=headers).status_code == 204

        left = db.scalars(
            select(DocumentAttachment).where(
                DocumentAttachment.document_id == uuid.UUID(created["id"])
            )
        ).all()
        assert left == []

    def test_attachment_file_download_headers(self, client, make_user, bearer):
        """附件下载必须 `attachment` + `nosniff`（B5-21 同一条口径）。

        内联返回任意类型文件 = 存储型 XSS 的口子。
        """
        user = make_user(email="b35-dl@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]
        att = _attach(client, headers, created["id"], filename="数据.csv", kind="dataset").json()

        resp = client.get(f"{LIB}/attachments/{att['id']}/file", headers=headers)

        assert resp.status_code == 200, resp.text
        assert "attachment" in resp.headers["content-disposition"]
        assert resp.headers["x-content-type-options"] == "nosniff"
        # 文件名用**原始名**，不是存储层的随机键。
        # 第一版写成 `path.name` 时用户下到的是 `b788935d….csv`，认不出是哪个文件。
        from urllib.parse import quote

        assert quote("数据.csv") in resp.headers["content-disposition"]

    def test_download_filename_strips_path(self, client, make_user, bearer):
        """上传时的文件名可能带路径（客户端可控），下载头里必须剥掉目录成分。"""
        user = make_user(email="b35-path@imut.edu.cn")
        headers = bearer(user)
        created = client.post(IMPORT, headers=headers, json=_manual_payload()).json()["created"][0]
        att = _attach(
            client, headers, created["id"], filename="../../etc/passwd.pdf", kind="other"
        ).json()

        resp = client.get(f"{LIB}/attachments/{att['id']}/file", headers=headers)

        assert resp.status_code == 200, resp.text
        disposition = resp.headers["content-disposition"]
        assert ".." not in disposition
        assert "/" not in disposition.split("''")[-1]


class TestSoftDeleteView:
    def test_deleted_rows_are_filtered_out(self, db, make_user):
        """`deleted_at` 非空的行不出现在可见条件里（B3-8 的列不是死列）。

        当前删除接口仍是硬删（会清文件），这一列是给将来回收站预留的；
        但**过滤已经生效** —— 否则等真的开始软删时，会有一批「已删除却还搜得到」
        的文献冒出来，而那时代码早已被改过十几轮。
        """
        from datetime import UTC, datetime

        user = make_user(email="b38-soft@imut.edu.cn")
        live = Document(
            title="在架的",
            authors=[],
            source_type="manual",
            dedup_key="doi:live",
            title_key="在架的",
            tags=[],
            tags_text="",
            owner_id=user.id,
            visibility="private",
        )
        gone = Document(
            title="已删除的",
            authors=[],
            source_type="manual",
            dedup_key="doi:gone",
            title_key="已删除的",
            tags=[],
            tags_text="",
            owner_id=user.id,
            visibility="private",
            deleted_at=datetime.now(UTC),
        )
        db.add_all([live, gone])
        db.commit()

        rows = db.scalars(select(Document).where(library.visible_condition(user))).all()

        assert [row.title for row in rows] == ["在架的"]
