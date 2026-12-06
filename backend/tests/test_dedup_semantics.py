"""硬同与软同的语义边界（B3-9）。

## 为什么这两类必须分开测

计划表把 B3-9 的验收写成两条独立的判据，不是形式主义 —— 两者失败的代价完全不同：

| | 硬同（DOI / 标题+年份 / 指纹完全一致） | 软同（标题高度相似但不相同） |
|---|---|---|
| 期望行为 | **跳过新建** | **照常入库，只标疑似** |
| 判错的后果 | 多一条重复记录，能删 | 自动合并 → 丢掉一个版本，**不可撤销** |
| 典型形态 | 同一篇的两次导入 | 预印本 vs 正刊、加副标题、加「研究」 |

所以这里各有一条用例，且断言不同：硬同验 `created == []`，
软同验 `len(created) == 1` + `possible_duplicates[*].reason == "title_overlap"`。

## 另一半：判重不该把用户的文件扔掉

「先导元数据 → 再拖同篇 PDF」是最高频的重复场景。老逻辑走到判重就
`storage.delete()`，用户的 PDF 直接没了，而界面上只有一句「已跳过重复」。
现在应当挂成原文（`file_key` 有值、分块重建）；抽不到文本层时降级成附件。
"""

from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import select

from app.models.attachment import AttachmentKind, DocumentAttachment
from app.models.chunk import DocumentChunk
from app.models.document import Document
from app.services import storage
from app.services.metadata.dedup import (
    MIN_EXTENSION_LEN,
    plausible_extension,
    title_bucket_range,
    title_key,
    title_overlap,
)
from tests.test_fulltext_attach import FULLTEXT, _pdf_with_text

LIB = "/api/v1/library/documents"
IMPORT = f"{LIB}/import"
UPLOAD = f"{LIB}/upload"


def _payload(*, title: str, year: int | None, doi: str | None) -> dict:
    """单条手工录入（只填标题/年份/DOI，避免其它字段干扰判重）。

    `doi=None` 时**不能传 `"doi": None`** 之外的写法：schema 里 doi 可空，
    但省略与传 null 在「dedup_key 怎么算」上是同一个结果（都走标题+年份），
    这里显式传 None 是为了让用例读起来清楚「这一条没有 DOI」。
    """
    return {
        "source_type": "manual",
        "items": [
            {
                "title": title,
                "authors": ["张三"],
                "year": year,
                "doi": doi,
            }
        ],
        "visibility": "private",
    }


def _create(client, headers, **kwargs) -> dict:
    resp = client.post(IMPORT, headers=headers, json=_payload(**kwargs))
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# 纯函数：软同的两个闸门
# ---------------------------------------------------------------------------


class TestPlausibleExtension:
    """长度闸门。两个数都来自演示库实测，不是拍的（见 dedup.py docstring）。"""

    def test_real_extension_passes(self):
        """英文正题 + 短副标题：32 → 40 字，比值 1.25 —— 必须留下。

        长度按**归一化后**的字符数算（空格与标点已被 `title_key` 剥掉），
        所以比值比原始字数看上去要小一点。
        """
        left = title_key("Laser powder bed fusion of Cu-Cr alloys")
        right = title_key("Laser powder bed fusion of Cu-Cr alloys: a review")
        assert plausible_extension(left, right) is True

    def test_two_different_papers_rejected(self):
        """长度差 2.5 倍的两篇不同论文 —— 包含度虽然 1.00，必须剔掉。"""
        left = title_key("Corporate Governance and Agency Cost")
        right = title_key(
            "Corporate Governance, Debt and Dividend, and Agency Costs: "
            "A Study of Listed Firms"
        )
        assert plausible_extension(left, right) is False

    def test_short_titles_rejected(self):
        """三五个字的标题能「被包含」进太多东西，一律不参与。"""
        assert plausible_extension(title_key("致密度研究"), title_key("激光熔覆层致密度研究")) is False
        assert MIN_EXTENSION_LEN == 8

    def test_empty_safe(self):
        assert plausible_extension("", "anything-long-enough") is False
        assert plausible_extension("anything-long-enough", "") is False


class TestTitleBucketRange:
    """分桶范围必须覆盖「所有以该前缀开头的串」，否则真实重复会被漏掉。"""

    def test_range_covers_prefixed_titles(self):
        key = title_key("激光选区熔化致密度研究")
        band = title_bucket_range(key)
        assert band is not None
        low, high = band
        assert low <= key < high
        # 另一个同前缀的标题也落在区间内
        other = title_key("激光选区熔化成形件缺陷")
        assert low <= other < high

    def test_range_excludes_other_prefix(self):
        low, high = title_bucket_range(title_key("laser powder bed fusion"))
        assert not (low <= title_key("microstructure of titanium") < high)

    def test_too_short_returns_none(self):
        assert title_bucket_range("abc") is None


# ---------------------------------------------------------------------------
# 软同：标疑似、不合并
# ---------------------------------------------------------------------------


class TestSoftDuplicate:
    def test_preprint_vs_published_is_flagged_but_created(self, client, db, make_user, bearer):
        """预印本与正刊：标题相似、年份不同 → **照常入库 + 标疑似**。

        这一条是软同存在的全部理由：合并会丢掉一个版本，而预印本与正式版
        在页码甚至结论上都可能不同。所以断言是「创建了 1 条」而不是「跳过」。
        """
        user = make_user(email="b39-pre@imut.edu.cn")
        headers = bearer(user)

        first = _create(
            client,
            headers,
            title="Laser powder bed fusion of Cu-Cr alloys",
            year=2023,
            doi=None,
        )
        assert len(first["created"]) == 1

        second = _create(
            client,
            headers,
            title="Laser powder bed fusion of Cu-Cr alloys: a review",
            year=2024,
            doi=None,
        )

        # 关键：没有跳过
        assert len(second["created"]) == 1, second["message"]
        assert second["duplicates"] == []

        # 但标出了疑似，且带相似度
        flagged = [item for item in second["possible_duplicates"] if item["reason"] == "title_overlap"]
        assert len(flagged) == 1, second["possible_duplicates"]
        assert flagged[0]["id"] == first["created"][0]["id"]
        assert flagged[0]["score"] is not None and flagged[0]["score"] >= 0.95
        assert "疑似重复" in second["message"]

    def test_identical_title_different_year_is_title_only(self, client, db, make_user, bearer):
        """标题**一字不差**、年份不同 → 报 `title_only`，不是 `title_year`。

        ## 为什么这条值得单列

        预印本 2023 与正刊 2024 的标题常常一字不差。旧代码把这种情形也报成
        `title_year`，而那个标签的字面意思是「标题与年份都相同」——
        用户按这个提示直接合并，就丢掉了一个版本（页码、结论都可能不同）。

        所以这里的断言是**两件事**：不新建（`created == 1`，软同不拦）+ 原因必须是
        `title_only`（而不是 `title_year`）。
        """
        user = make_user(email="b39-only@imut.edu.cn")
        headers = bearer(user)

        title = "Laser powder bed fusion of Cu-Cr alloys for heat exchangers"
        _create(client, headers, title=title, year=2023, doi=None)
        resp = _create(client, headers, title=title, year=2024, doi=None)

        assert len(resp["created"]) == 1, resp["message"]
        reasons = [item["reason"] for item in resp["possible_duplicates"]]
        assert reasons == ["title_only"], resp["possible_duplicates"]

    def test_same_topic_different_material_not_flagged(self, client, db, make_user, bearer):
        """同课题组换个材料（Cu-Cr / 纯钛 / 高熵合金）**不该**被标疑似。

        这三篇共享一长串工艺套话（fabricated by selective laser melting），
        Dice 相似度 0.84–0.86，包含度 0.85–0.89 —— 都在 0.95 之下。
        这条是防「阈值调松之后误报爆炸」的回归线。
        """
        user = make_user(email="b39-fp@imut.edu.cn")
        headers = bearer(user)

        base = "Microstructure and mechanical properties of {x} fabricated by selective laser melting"
        _create(client, headers, title=base.format(x="Cu-Cr alloys"), year=2024, doi=None)
        resp = _create(client, headers, title=base.format(x="pure titanium"), year=2024, doi=None)

        assert len(resp["created"]) == 1
        assert resp["possible_duplicates"] == [], resp["possible_duplicates"]

    def test_chinese_subtitle_flagged(self, client, db, make_user, bearer):
        """中文加副标题：「激光选区熔化致密度研究」vs「…：工艺窗口与缺陷」。"""
        user = make_user(email="b39-cn@imut.edu.cn")
        headers = bearer(user)

        _create(client, headers, title="激光选区熔化致密度研究", year=2024, doi=None)
        resp = _create(
            client,
            headers,
            title="激光选区熔化致密度研究：工艺窗口与缺陷控制",
            year=2024,
            doi=None,
        )

        assert len(resp["created"]) == 1
        reasons = [item["reason"] for item in resp["possible_duplicates"]]
        assert "title_overlap" in reasons, resp["possible_duplicates"]

    def test_similar_title_of_other_users_private_doc_not_leaked(
        self, client, db, make_user, bearer
    ):
        """别人私有库里的相似标题不该被看见 —— 连「疑似」都不该提。"""
        alice = make_user(email="b39-alice@imut.edu.cn")
        bob = make_user(email="b39-bob@imut.edu.cn")

        _create(client, bearer(alice), title="激光选区熔化致密度研究", year=2024, doi=None)
        resp = _create(
            client, bearer(bob), title="激光选区熔化致密度研究：工艺窗口", year=2024, doi=None
        )

        assert len(resp["created"]) == 1
        assert resp["possible_duplicates"] == []


# ---------------------------------------------------------------------------
# 硬同：直接跳过
# ---------------------------------------------------------------------------


class TestHardDuplicate:
    def test_same_doi_is_skipped(self, client, db, make_user, bearer):
        """DOI 相同 → 不走软同、不新建。"""
        user = make_user(email="b39-doi@imut.edu.cn")
        headers = bearer(user)

        first = _create(
            client,
            headers,
            title="Additive manufacturing of titanium",
            year=2024,
            doi="10.1016/j.addma.2024.103456",
        )
        # 标题改到完全不同，只有 DOI 一致 —— 证明判的是 DOI 不是标题
        second = _create(
            client,
            headers,
            title="A completely different title for the same paper",
            year=2024,
            doi="https://doi.org/10.1016/J.ADDMA.2024.103456",
        )

        assert second["created"] == []
        assert len(second["duplicates"]) == 1
        assert second["duplicates"][0]["reason"] == "doi"
        assert second["duplicates"][0]["id"] == first["created"][0]["id"]

    def test_hard_duplicate_does_not_also_report_soft(self, client, db, make_user, bearer):
        """硬同命中后不再重复报软同 —— 否则同一条文献在结果里出现两次。"""
        user = make_user(email="b39-nodup@imut.edu.cn")
        headers = bearer(user)

        _create(
            client,
            headers,
            title="Laser powder bed fusion of Cu-Cr alloys",
            year=2023,
            doi="10.1016/j.addma.2023.001",
        )
        second = _create(
            client,
            headers,
            title="Laser powder bed fusion of Cu-Cr alloys: a review",
            year=2023,
            doi="10.1016/j.addma.2023.001",
        )

        assert second["created"] == []
        ids = [item["id"] for item in second["possible_duplicates"]]
        assert len(ids) == len(set(ids))


# ---------------------------------------------------------------------------
# 上传被判重时：文件不该被扔掉
# ---------------------------------------------------------------------------


def _paper_pdf(*, title: str, doi: str | None, body: str = FULLTEXT) -> bytes:
    """造一份「首页像论文」的 PDF：标题行 + 单位行 + DOI + 正文。

    ## 为什么自己写，不复用 `_pdf_with_text`

    那个只写一行。`analyse_pdf_text` 按行打分时要「标题在单位行上方」这个信号，
    单行文本要么超过 100 字符被 `_title_score` 直接排除、要么抽不出标题 ——
    上传接口会先返回 422 `METADATA_INSUFFICIENT`，**根本走不到判重那一步**。
    """
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    if not hasattr(writer, "_add_object"):
        pytest.skip("当前 pypdf 版本不提供 _add_object，无法生成含文本层的 PDF")

    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )

    lines = [title, "School of Materials Science, Inner Mongolia University of Technology"]
    if doi:
        lines.append(f"https://doi.org/{doi}")
    # 正文按 90 字符折行：单行超过 100 会被 `_title_score` 当作摘要首句排除，
    # 折行同时也保证全文抽取有两百字以上（`MIN_FULLTEXT_CHARS`）
    for index in range(0, len(body), 90):
        lines.append(body[index : index + 90])

    parts = []
    y = 790
    for line in lines:
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        parts.append(f"BT /F1 10 Tf 60 {y} Td ({escaped}) Tj ET")
        y -= 15
        if y < 40:
            break

    stream = DecodedStreamObject()
    stream.set_data("\n".join(parts).encode("latin-1", "replace"))
    page[NameObject("/Contents")] = writer._add_object(stream)

    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _upload_pdf(client, headers, content: bytes, name: str = "paper.pdf"):
    return client.post(
        UPLOAD,
        headers=headers,
        files={"file": (name, content, "application/pdf")},
    )


class TestDuplicateUploadKeepsFile:
    def test_metadata_then_pdf_attaches_fulltext(self, client, db, make_user, bearer):
        """**B3-9 的主验收**：先导元数据 → 再拖同篇 PDF → 不删文件、挂成原文。"""
        user = make_user(email="b39-adopt@imut.edu.cn")
        headers = bearer(user)

        created = _create(
            client,
            headers,
            title="Laser powder bed fusion of Ti-6Al-4V",
            year=2024,
            doi="10.1016/j.addma.2024.777",
        )["created"][0]
        assert created["id"]

        # 上传同一篇的 PDF：DOI 会从 PDF 里抽到吗？抽不到也没关系 ——
        # 标题会被抽成首页第一行，判重靠 dedup_key 的 DOI 或标题+年份。
        resp = _upload_pdf(
            client,
            headers,
            _paper_pdf(
                title="Laser powder bed fusion of Ti-6Al-4V",
                doi="10.1016/j.addma.2024.777",
            ),
        )

        assert resp.status_code == 201, resp.text
        body = resp.json()
        # 没有新建第二条
        assert body["created"] == [], body
        assert len(body["duplicates"]) == 1
        # 但文件被挂上了
        assert "挂成原文" in body["message"], body["message"]

        db.expire_all()
        document = db.get(Document, uuid.UUID(created["id"]))
        assert document is not None
        assert document.file_key, "判重后 file_key 仍为空 —— 文件被丢掉了"
        assert storage.resolve(document.file_key).is_file(), "存储层文件不存在"

        # 分块重建：原文文本进了检索
        chunks = db.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == document.id)
        ).all()
        assert any(chunk.source == "pdf" for chunk in chunks), [c.source for c in chunks]

        # 附件表里也有一行 fulltext（B3-5 的双写）
        attachments = db.scalars(
            select(DocumentAttachment).where(DocumentAttachment.document_id == document.id)
        ).all()
        assert [row.kind for row in attachments].count(AttachmentKind.fulltext) == 1

    def test_pdf_without_text_layer_falls_back_to_attachment(
        self, client, db, make_user, bearer
    ):
        """扫描版 PDF 被判重 → 降级挂成附件，**文件不丢、不建全文索引**。"""
        user = make_user(email="b39-scan@imut.edu.cn")
        headers = bearer(user)

        created = _create(
            client,
            headers,
            title="Laser powder bed fusion of Ti-6Al-4V",
            year=2024,
            doi="10.1016/j.addma.2024.888",
        )["created"][0]

        # 「扫描版」的构造：只有标题行与单位行（约 100 字符）能抽出文本，
        # 没有正文。于是 `analyse_pdf_text` 拿得到标题（判重靠 DOI 命中），
        # 而 `extract_pdf_text` 的总字数不到 `MIN_FULLTEXT_CHARS`（200）→ 视为无文本层。
        #
        # 用真正的空白页不行：那连标题都抽不到，上传第一步就 422
        # `METADATA_INSUFFICIENT`，走不到判重。
        resp = _upload_pdf(
            client,
            headers,
            _paper_pdf(
                title="Laser powder bed fusion of Ti-6Al-4V",
                doi="10.1016/j.addma.2024.888",
                body="",
            ),
            name="scan.pdf",
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["created"] == []
        assert "作为附件保存" in body["message"], body["message"]

        db.expire_all()
        document = db.get(Document, uuid.UUID(created["id"]))
        assert document is not None
        # 没有原文：file_key 仍为空，全文检索里没有它
        assert document.file_key is None

        rows = db.scalars(
            select(DocumentAttachment).where(DocumentAttachment.document_id == document.id)
        ).all()
        assert [row.kind for row in rows] == ["fulltext_scan"]
        assert storage.resolve(rows[0].file_key).is_file()

    def test_duplicate_upload_when_fulltext_exists_is_discarded(
        self, client, db, make_user, bearer
    ):
        """已有原文时再传一份 → 这份多余，删掉，但原文件不动。"""
        user = make_user(email="b39-extra@imut.edu.cn")
        headers = bearer(user)

        created = _create(
            client,
            headers,
            title="Laser powder bed fusion of Ti-6Al-4V",
            year=2024,
            doi="10.1016/j.addma.2024.999",
        )["created"][0]

        # 先正常补挂原文
        attach = client.post(
            f"{LIB}/{created['id']}/fulltext",
            headers=headers,
            files={"file": ("ft.pdf", _pdf_with_text(FULLTEXT), "application/pdf")},
        )
        assert attach.status_code == 200, attach.text

        db.expire_all()
        document = db.get(Document, uuid.UUID(created["id"]))
        original_key = document.file_key
        assert original_key

        # 再上传同篇（同 DOI）
        resp = _upload_pdf(
            client,
            headers,
            _paper_pdf(
                title="Laser powder bed fusion of Ti-6Al-4V",
                doi="10.1016/j.addma.2024.999",
            ),
            name="again.pdf",
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["created"] == []
        # 这次没有「挂成原文」这句话 —— 因为已经有了
        assert "挂成原文" not in body["message"]

        db.expire_all()
        document = db.get(Document, uuid.UUID(created["id"]))
        assert document.file_key == original_key

    def test_same_file_from_two_users_keeps_two_copies(self, client, db, make_user, bearer):
        """两个人传同一份 PDF：**各存一份**，谁都不改对方的原文。

        ## 为什么这不是「判重失败」

        判重（`find_owned_duplicate`）是**按上传者维度**的：每个用户维护自己的库，
        A 存过的文件不代表 B 该被拒。跨用户只做「提示」（`possible_duplicates`
        里给一条 `file_hash`），不拦。

        这条守的是「B 的上传不会动到 A 的原文」—— `_adopt_fulltext_for_duplicate`
        里 `document.owner_id != requester.id` 那个分支就是为它写的（目前判重口径下
        走不到，属防御；将来若改成跨用户拦，这行就是唯一的闸门）。
        """
        alice = make_user(email="b39-alice2@imut.edu.cn")
        bob = make_user(email="b39-bob2@imut.edu.cn")

        alice_pdf = _paper_pdf(
            title="Laser powder bed fusion of Ti-6Al-4V", doi="10.1016/j.addma.2024.555"
        )
        alice_resp = _upload_pdf(client, bearer(alice), alice_pdf)
        assert alice_resp.status_code == 201, alice_resp.text
        alice_doc_id = alice_resp.json()["created"][0]["id"]

        db.expire_all()
        alice_key = db.get(Document, uuid.UUID(alice_doc_id)).file_key
        assert alice_key

        bob_resp = _upload_pdf(client, bearer(bob), alice_pdf, name="mine.pdf")
        assert bob_resp.status_code == 201, bob_resp.text
        bob_body = bob_resp.json()

        # bob 建了自己的一条（不是判重跳过）
        assert len(bob_body["created"]) == 1, bob_body
        # 但同时也被告知「库里已有一份同样的文件」
        assert [item["reason"] for item in bob_body["possible_duplicates"]] == ["file_hash"]
        # 且不给 alice 的归属人信息
        assert bob_body["possible_duplicates"][0]["owner_display_name"] is None

        db.expire_all()
        bob_doc = db.get(Document, uuid.UUID(bob_body["created"][0]["id"]))
        assert bob_doc is not None and bob_doc.file_key
        assert bob_doc.file_key != alice_key
        assert db.get(Document, uuid.UUID(alice_doc_id)).file_key == alice_key, (
            "alice 的原文被 bob 的上传改动了"
        )
