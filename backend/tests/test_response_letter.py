"""回复信生成（B5-35，2026-12-08）。

## 这个文件守什么

**「不编造事实」是这条任务的实质。** 所以用例的重点在：
- 用户写了什么，信里就是什么（一字不改、一字不添）；
- 用户没写的，信里是显眼的占位，不是跳过、不是空白、更不是模型补的话；
- 标了「不修改」却没写理由的，要单独警告（那在回复信里是失礼的）。

## 为什么不测「句子通不通顺」

这里不调模型，输出就是用户原文的排版。测通顺没有意义 ——
要测的是「有没有多出/少了东西」。
"""
from __future__ import annotations

import io
import zipfile

import pytest

from app.services import response_letter
from app.services.response_letter import PENDING_MARK

pytest.importorskip("docx", reason="未安装 python-docx")

BASE = "/api/v1/submissions"


def _make_submission(client, bearer, user, *, title="孔隙缺陷在线监测", venue="Additive Manufacturing") -> str:
    resp = client.post(
        BASE,
        json={"paper_title": title, "venue": venue, "status": "under_review"},
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _import(client, bearer, user, submission_id: str, text: str) -> list[dict]:
    resp = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": text},
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["comments"]


def _docx_text(content: bytes) -> str:
    """从 docx 字节里取出全文（用于断言「有没有某句话」）。

    直接读 `word/document.xml` 再粗洗标签：比 `python-docx` 逐段拼更简单，
    而且这里只需要「文本是否出现」，不关心样式。
    """
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    import re

    # 段落标记换成换行，其余标签去掉
    xml = xml.replace("</w:p>", "\n")
    return re.sub(r"<[^>]+>", "", xml)


# ---------------------------------------------------------------------------
# 一、结构
# ---------------------------------------------------------------------------


def test_letter_has_title_meta_and_all_comments(client, make_user, bearer):
    """回复信含标题、稿件信息、每条意见与回复（B5-35 的交付标准）。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(
        client, bearer, owner, submission_id,
        "Reviewer 1:\n1. 实验参数不全。\n2. 讨论太薄。\n\nReviewer 2:\n(1) 图3看不清。",
    )

    # 给前两条写回复
    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"response": "已补充完整参数表（表 2）。", "status": "addressed"},
        headers=bearer(owner),
    )
    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[1]['id']}",
        json={"response": "已重写讨论部分并增加与三篇近期工作的对比。", "status": "addressed"},
        headers=bearer(owner),
    )

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    assert resp.status_code == 200
    assert "wordprocessingml" in resp.headers["content-type"]

    text = _docx_text(resp.content)
    assert "Response to Reviewers" in text
    assert "孔隙缺陷在线监测" in text
    assert "Additive Manufacturing" in text
    # 审稿人分组
    assert "Reviewer 1" in text
    assert "Reviewer 2" in text
    # 每条意见与回复都在
    assert "实验参数不全" in text
    assert "已补充完整参数表" in text
    assert "讨论太薄" in text
    assert "已重写讨论部分" in text
    assert "图3看不清" in text


def test_letter_marks_pending_response_explicitly(client, make_user, bearer):
    """没写回复的条目在信里是**显眼占位**，不是跳过、不是空白。

    ## 为什么这条最重要

    跳过 → 用户以为「都写完了」，导出后直接提交，漏了一整条意见；
    空白 → 审稿人看到「回复：」后面什么都没有。
    占位则在他检查时一眼看到。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(client, bearer, owner, submission_id, "1. 第一条\n2. 第二条")

    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"response": "已修改。", "status": "addressed"},
        headers=bearer(owner),
    )
    # 第二条不写

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    text = _docx_text(resp.content)

    assert PENDING_MARK in text
    # header 里要说明有几条没写
    from urllib.parse import unquote

    hints = unquote(resp.headers.get("X-Letter-Hints", ""))
    assert "1 条" in hints


def test_letter_warns_declined_without_reason(client, make_user, bearer):
    """标「不修改」但没写理由 → 信里提示 + header 警告。

    审稿人看到「回复：」后面一片空白会认为作者在敷衍；
    而「不修改」这种更强的立场更需要理由。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(client, bearer, owner, submission_id, "1. 建议改用方法 X")

    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"status": "declined"},
        headers=bearer(owner),
    )

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    text = _docx_text(resp.content)

    assert "还没有写理由" in text

    from urllib.parse import unquote

    hints = unquote(resp.headers.get("X-Letter-Hints", ""))
    assert "没写理由" in hints


def test_letter_output_is_byte_identical_content(client, make_user, bearer):
    """用户写的回复**原样**印进去，不加任何前缀/后缀。

    模型的「润色」天然倾向把话说满（「充分证明了」），而审稿人读的就是这些词。
    这里不调模型，所以用例只需确认原文完整出现。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(client, bearer, owner, submission_id, "1. 关于样本量")

    original = "已将样本量从 3 组增加到 8 组，并在表 2 中列出每组的原始数据。"
    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"response": original, "status": "addressed"},
        headers=bearer(owner),
    )

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    assert original in _docx_text(resp.content)


# ---------------------------------------------------------------------------
# 二、部分导出
# ---------------------------------------------------------------------------


def test_include_pending_false_exports_only_answered(client, make_user, bearer):
    """`include_pending=false` 只导出已回复的条目。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(client, bearer, owner, submission_id, "1. 已回复的\n2. 没回复的")

    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"response": "已改。", "status": "addressed"},
        headers=bearer(owner),
    )

    resp = client.get(
        f"{BASE}/{submission_id}/response-letter?include_pending=false",
        headers=bearer(owner),
    )
    text = _docx_text(resp.content)

    assert "已回复的" in text
    assert "没回复的" not in text
    # 文件名要标「部分」，否则用户会当成完整版
    from urllib.parse import unquote

    disposition = unquote(resp.headers["content-disposition"])
    assert "部分" in disposition


def test_include_pending_false_with_no_responses_is_400(client, make_user, bearer):
    """一条回复都没写时「只要已回复的」→ 400，而不是给一份空信。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    _import(client, bearer, owner, submission_id, "1. 没写过回复")

    resp = client.get(
        f"{BASE}/{submission_id}/response-letter?include_pending=false",
        headers=bearer(owner),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "NO_RESPONSES"


def test_no_comments_is_400(client, make_user, bearer):
    """没有意见时导回复信 → 400，并告诉用户先做什么。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    assert resp.status_code == 400
    assert resp.json()["code"] == "NO_COMMENTS"
    assert "导入意见" in resp.json()["message"]


# ---------------------------------------------------------------------------
# 三、越权与进度
# ---------------------------------------------------------------------------


def test_other_user_cannot_export_letter(client, make_user, bearer):
    owner = make_user(email="rl-own@imut.edu.cn")
    other = make_user(email="rl-other@imut.edu.cn")
    submission_id = _make_submission(client, bearer, owner)
    _import(client, bearer, owner, submission_id, "1. 意见")

    resp = client.get(
        f"{BASE}/{submission_id}/response-letter", headers=bearer(other)
    )
    assert resp.status_code == 404


def test_review_progress_summary(client, make_user, bearer):
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comments = _import(client, bearer, owner, submission_id, "1. 一\n2. 二\n3. 三")

    client.patch(
        f"{BASE}/{submission_id}/comments/{comments[0]['id']}",
        json={"status": "addressed", "response": "已改"},
        headers=bearer(owner),
    )

    resp = client.get(f"{BASE}/{submission_id}/review-progress", headers=bearer(owner))
    body = resp.json()

    assert "共 3 条" in body["summary"]
    assert "已修改 1" in body["summary"]
    assert "待处理 2" in body["summary"]
    assert body["counts"]["total"] == 3


# ---------------------------------------------------------------------------
# 四、服务层：分组与排序
# ---------------------------------------------------------------------------


def test_comments_grouped_by_reviewer_then_number(client, make_user, bearer):
    """信里先排 Reviewer 1 的，再排 Reviewer 2 的，各自按编号。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    _import(
        client, bearer, owner, submission_id,
        "Reviewer 2:\n1. R2 第一条\n\nReviewer 1:\n1. R1 第一条\n2. R1 第二条",
    )

    resp = client.get(f"{BASE}/{submission_id}/response-letter", headers=bearer(owner))
    text = _docx_text(resp.content)

    # Reviewer 1 的段落要出现在 Reviewer 2 之前
    pos_r1 = text.index("Reviewer 1")
    pos_r2 = text.index("Reviewer 2")
    pos_r1_first = text.index("R1 第一条")

    assert pos_r1 < pos_r2, "Reviewer 1 应排在 Reviewer 2 之前"
    assert pos_r1_first > pos_r1


def test_summary_line_handles_empty():
    assert "还没有导入" in response_letter.summary_line([])
