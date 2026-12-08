"""把图片解读存成文献笔记（B6-7，2026-12-08）。

## 为什么需要这条链路

图片理解在这之前是**能力无出口**：用户问出了有用的解读，看完就没了。
想留着只能自己复制粘贴，而多数人不复制。

## 这个文件守什么

1. **能从存储键推出文献**（`pdf-images/{doc_id}/…`）—— 用户不用手选；
2. **推不出时明确拒绝**，不猜一个「最近那篇」挂上去 ——
   猜错会让用户在**自己的文献**里读到一张不属于它的图的描述，
   而他会以为是 AI 认错了；
3. **问题与回答一起存** —— 只存回答的话，日后看不懂当初问的是什么。

## 为什么不用真调模型

`/vision/ask` 要调多模态模型（有网络、有费用）。这里只测「存」这一步：
把一段写死的 answer 存进笔记，验的是落库与归属，不是识别质量。
"""
from __future__ import annotations

import uuid

import pytest

from app.models.note import DocumentNote

BASE = "/api/v1/vision"


def _image_key(document_id, *, name: str = "abc123.png") -> str:
    """造一个 pdf-images 形状的存储键（与 `pdf_image_extract` 一致）。"""
    return f"pdf-images/{document_id.hex}/{uuid.uuid4().hex[:12]}/{name}"


# ---------------------------------------------------------------------------
# 一、从存储键推出文献
# ---------------------------------------------------------------------------


def test_save_note_infers_document_from_image_key(client, db, make_user, bearer, make_document):
    """`pdf-images/{doc_id}/…` 形状的键能自动推出文献，用户不用手选。"""
    owner = make_user()
    document = make_document(owner=owner, title="孔隙缺陷在线监测")

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": _image_key(document.id),
            "answer": "这张图展示了不同激光功率下的熔池形貌，功率升高时熔池变长。",
            "question": "这张图说明了什么？",
        },
        headers=bearer(owner),
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["document_id"] == str(document.id)
    assert body["document_title"] == "孔隙缺陷在线监测"

    note = db.get(DocumentNote, uuid.UUID(body["note_id"]))
    assert note is not None
    assert note.document_id == document.id
    # 问题与回答都要在：只存回答的话，日后看不懂当初问的是什么
    assert "这张图说明了什么？" in note.content
    assert "熔池形貌" in note.content
    # 标题带前缀，用户翻列表时能分清「手写摘录」与「AI 解读」
    assert note.title.startswith("配图解读：")


def test_save_note_accepts_hyphenated_uuid(client, make_user, bearer, make_document):
    """带连字符的 UUID 也能从键里认出来（32 位 hex 之外的一种写法）。"""
    owner = make_user()
    document = make_document(owner=owner)

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": f"pdf-images/{document.id}/x/y.png",   # 带连字符
            "answer": "图示为工艺流程图。",
        },
        headers=bearer(owner),
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["document_id"] == str(document.id)


def test_save_note_requires_document_when_key_is_not_pdf_image(client, make_user, bearer):
    """实验图表的键推不出文献 → 422，**不猜一个挂上去**。

    ## 为什么必须拒绝而不是兜底

    兜底成「最近一篇文献」会让用户在**自己的文献**里读到一张
    完全不属于它的图的描述 —— 而他会以为 AI 认错了图，
    不会想到是挂错了位置。这种错没有提示，只有困惑。
    """
    owner = make_user()

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": "experiment-figures/aaa/bbb/fig.png",
            "answer": "这张图是拉伸曲线。",
        },
        headers=bearer(owner),
    )

    assert resp.status_code == 422
    assert resp.json()["code"] == "DOCUMENT_REQUIRED"
    # 报错要告诉用户怎么办
    assert "指定" in resp.json()["message"]


def test_save_note_with_explicit_document_id(client, make_user, bearer, make_document):
    """显式传 `document_id` 时优先用它（推不出也能存）。"""
    owner = make_user()
    document = make_document(owner=owner, title="目标文献")

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": "experiment-figures/aaa/bbb/fig.png",
            "answer": "图示为断口形貌。",
            "document_id": str(document.id),
        },
        headers=bearer(owner),
    )

    assert resp.status_code == 201, resp.text
    assert resp.json()["document_id"] == str(document.id)


# ---------------------------------------------------------------------------
# 二、归属与越权
# ---------------------------------------------------------------------------


def test_cannot_save_note_to_others_document(client, make_user, bearer, make_document):
    """别人的文献 → 404（与文献详情同口径，不泄露存在性）。"""
    owner = make_user(email="v-own@imut.edu.cn")
    other = make_user(email="v-other@imut.edu.cn")
    document = make_document(owner=owner)

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": _image_key(document.id),
            "answer": "解读内容",
        },
        headers=bearer(other),
    )

    assert resp.status_code == 404


def test_save_note_with_others_document_id(client, make_user, bearer, make_document):
    """显式传别人的 document_id 也 404 —— 不能靠传 id 绕过。"""
    owner = make_user(email="v-own2@imut.edu.cn")
    other = make_user(email="v-other2@imut.edu.cn")
    document = make_document(owner=owner)

    resp = client.post(
        f"{BASE}/save-note",
        json={
            "image_key": "experiment-figures/x/y.png",
            "answer": "解读内容",
            "document_id": str(document.id),
        },
        headers=bearer(other),
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 三、标题生成
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer,expected_prefix",
    [
        ("这张图展示了熔池形貌。后面还有内容。", "配图解读：这张图展示了熔池形貌"),
        ("图示为工艺流程图！", "配图解读：图示为工艺流程图"),
        ("First sentence. Second sentence.", "配图解读：First sentence"),
    ],
)
def test_note_title_takes_first_sentence(answer: str, expected_prefix: str):
    """标题取第一句 —— 十几条笔记全叫「配图解读」时分不清哪条是哪条。"""
    from app.api.v1.vision import _note_title

    assert _note_title(answer) == expected_prefix


def test_note_title_truncates_long_sentence():
    from app.api.v1.vision import _note_title

    title = _note_title("字" * 100)
    assert len(title) <= 45
    assert title.endswith("…")


def test_note_title_handles_empty_answer():
    from app.api.v1.vision import _note_title

    # 空回答理论上进不来（schema 限 min_length=1），但函数自己不该崩
    assert _note_title("") == "配图解读"


# ---------------------------------------------------------------------------
# 四、审计
# ---------------------------------------------------------------------------


def test_save_note_writes_audit(client, db, make_user, bearer, make_document):
    """写审计，detail 里带 `source=vision` —— 能区分「AI 解读」与「手写摘录」。"""
    from sqlalchemy import select

    from app.models.audit import AuditLog

    owner = make_user()
    document = make_document(owner=owner)

    client.post(
        f"{BASE}/save-note",
        json={"image_key": _image_key(document.id), "answer": "解读内容。", "question": "问什么"},
        headers=bearer(owner),
    )

    rows = db.scalars(
        select(AuditLog).where(AuditLog.action == "document.note.create")
    ).all()
    assert len(rows) == 1
    assert rows[0].detail.get("source") == "vision"
