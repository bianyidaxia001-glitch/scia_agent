"""导师留言附件测试（11.15 会议议题四：沟通要能传文件）。

## 守的六条不变量

1. **收发双方都能传** —— 导师传资料、学生交作业，双向可用；
2. **`side` 由角色判定，不由前端传** —— 否则可伪造「导师发的」；
3. **只有当事人能下载** —— 其他学生 404，admin 也不额外放开；
4. **只有上传者本人能删** —— 对方不能删你传的东西（403 而非 404，因为
   他确实「看得见」这个附件，只是没权限删）；
5. **越权一律 404** —— 与「不存在」响应一致，不能用 id 枚举；
6. **文件真的落盘、内容一致** —— 只测状态码会漏掉「记了记录但没写文件」。

## 为什么 storage 要 patch 到 tmp_path

真跑会把测试文件写进 `backend/storage/mentor-attachments/`，越攒越多且污染仓库。
`settings.storage_dir_path` 是 storage 模块实际读取的属性（不是 `STORAGE_ROOT`），
patch 错名字不会报错，只会静默写到真目录 —— 所以这里显式断言落盘位置。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.mentor_feedback import (
    MentorAttachmentSide,
    MentorFeedback,
    MentorFeedbackAttachment,
)
from app.models.user import User, UserRole, UserStatus

BASE = "/api/v1/mentor"
CREATE = f"{BASE}/students/{{student_id}}/feedback"
UPLOAD = f"{BASE}/feedback/{{feedback_id}}/attachments"
DOWNLOAD = f"{BASE}/attachments/{{attachment_id}}"


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    """所有用例的文件都落在临时目录，不碰仓库里的 storage。"""
    monkeypatch.setattr(
        type(get_settings()), "storage_dir_path", property(lambda self: tmp_path)
    )
    return tmp_path


def _user(db, *, email: str, role: UserRole, mentor_id=None) -> User:
    user = User(
        email=email,
        username=email.split("@")[0],
        full_name=email.split("@")[0],
        hashed_password="x",
        role=role.value,
        status=UserStatus.approved.value,
        mentor_id=mentor_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def trio(db):
    """一个导师 + 两个学生（都挂在该导师名下）。"""
    mentor = _user(db, email="m@x.edu.cn", role=UserRole.mentor)
    stu_a = _user(db, email="a@x.edu.cn", role=UserRole.member, mentor_id=mentor.id)
    stu_b = _user(db, email="b@x.edu.cn", role=UserRole.member, mentor_id=mentor.id)
    return mentor, stu_a, stu_b


def _make_feedback(client, bearer, mentor, student) -> str:
    resp = client.post(
        CREATE.format(student_id=student.id),
        json={"content": "方法部分补充熔池尺寸依据", "kind": "task"},
        headers=bearer(mentor),
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _upload(client, bearer, user, feedback_id, *, name="批注.txt", body=b"hello", ctype="text/plain"):
    return client.post(
        UPLOAD.format(feedback_id=feedback_id),
        files={"file": (name, body, ctype)},
        headers=bearer(user),
    )


# ---------------- 上传 ----------------


def test_mentor_can_attach(client, bearer, trio):
    """导师上传成功，且返回整条留言（前端要直接刷新列表）。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = _upload(client, bearer, mentor, fid)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["attachments"]) == 1
    item = body["attachments"][0]
    assert item["file_name"] == "批注.txt"
    assert item["file_size"] == 5
    assert item["side"] == MentorAttachmentSide.mentor.value


def test_student_can_attach(client, bearer, trio):
    """学生也能传 —— 交作业是这条需求的核心场景。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = _upload(client, bearer, stu_a, fid, name="作业.md", body=b"# done")
    assert resp.status_code == 200
    item = resp.json()["attachments"][0]
    assert item["side"] == MentorAttachmentSide.student.value


def test_both_sides_accumulate(client, bearer, trio):
    """同一条留言下导师和学生各传一个，列表里要都在且能区分。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    _upload(client, bearer, mentor, fid, name="资料.pdf", body=b"pdf")
    resp = _upload(client, bearer, stu_a, fid, name="作业.md", body=b"md")

    items = resp.json()["attachments"]
    assert len(items) == 2
    by_side = {item["side"]: item["file_name"] for item in items}
    assert by_side[MentorAttachmentSide.mentor.value] == "资料.pdf"
    assert by_side[MentorAttachmentSide.student.value] == "作业.md"


def test_side_is_decided_by_role_not_payload(client, bearer, trio):
    """`side` 不能被前端指定。

    学生上传时手动塞 `side=mentor`，后端必须忽略并记成 student ——
    否则学生可以把作业标成「导师给的资料」。
    """
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = client.post(
        UPLOAD.format(feedback_id=fid),
        files={"file": ("x.md", b"x", "text/markdown")},
        data={"side": "mentor"},
        headers=bearer(stu_a),
    )
    assert resp.status_code == 200
    assert resp.json()["attachments"][0]["side"] == MentorAttachmentSide.student.value


def test_unrelated_user_cannot_attach(client, bearer, db, trio):
    """不是当事人（另一个导师的学生）上传 → 404，不泄露留言存在性。"""
    mentor, stu_a, _ = trio
    outsider = _user(db, email="o@x.edu.cn", role=UserRole.member)
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = _upload(client, bearer, outsider, fid)
    assert resp.status_code == 404
    assert resp.json()["code"] == "FEEDBACK_NOT_FOUND"


def test_empty_file_rejected(client, bearer, trio, db):
    """空文件要拒，且不留孤儿记录。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = _upload(client, bearer, mentor, fid, body=b"")
    assert resp.status_code == 400
    assert resp.json()["code"] == "ATTACHMENT_EMPTY"
    assert list(db.scalars(select(MentorFeedbackAttachment)).all()) == []


def test_attachment_count_capped(client, bearer, trio):
    """单条留言附件数有上限，防止一次传几十个把列表撑爆。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    for index in range(10):
        assert _upload(client, bearer, mentor, fid, name=f"f{index}.txt").status_code == 200

    resp = _upload(client, bearer, mentor, fid, name="overflow.txt")
    assert resp.status_code == 400
    assert resp.json()["code"] == "ATTACHMENT_TOO_MANY"


# ---------------- 下载 ----------------


def test_both_parties_can_download(client, bearer, trio):
    """导师和学生都能取到，且内容与上传一致。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    payload = "熔池尺寸按 V = P/(ρ·c·ΔT) 估算".encode()
    aid = _upload(client, bearer, mentor, fid, body=payload).json()["attachments"][0]["id"]

    for who in (mentor, stu_a):
        resp = client.get(DOWNLOAD.format(attachment_id=aid), headers=bearer(who))
        assert resp.status_code == 200, f"{who.email} 下载失败"
        assert resp.content == payload


def test_outsider_cannot_download(client, bearer, db, trio):
    """无关的人下载 → 404。admin 也不例外（留言是私人沟通）。"""
    mentor, stu_a, _ = trio
    outer = _user(db, email="o@x.edu.cn", role=UserRole.member)
    admin = _user(db, email="root@x.edu.cn", role=UserRole.admin)
    fid = _make_feedback(client, bearer, mentor, stu_a)
    aid = _upload(client, bearer, mentor, fid).json()["attachments"][0]["id"]

    for who in (outer, admin):
        resp = client.get(DOWNLOAD.format(attachment_id=aid), headers=bearer(who))
        assert resp.status_code == 404, f"{who.email} 不该能下载"


def test_download_missing_file_returns_404(client, bearer, trio, _isolated_storage):
    """记录在但磁盘文件丢了 → 404 ATTACHMENT_MISSING，不能 500。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)
    aid = _upload(client, bearer, mentor, fid).json()["attachments"][0]["id"]

    # 删掉磁盘文件，模拟数据不一致
    for path in _isolated_storage.rglob("*"):
        if path.is_file():
            path.unlink()

    resp = client.get(DOWNLOAD.format(attachment_id=aid), headers=bearer(mentor))
    assert resp.status_code == 404
    assert resp.json()["code"] == "ATTACHMENT_MISSING"


# ---------------- 删除 ----------------


def test_uploader_can_delete_own(client, bearer, trio, db):
    """上传者能删自己的，删后记录消失。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)
    aid = _upload(client, bearer, stu_a, fid).json()["attachments"][0]["id"]

    resp = client.delete(DOWNLOAD.format(attachment_id=aid), headers=bearer(stu_a))
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True
    assert list(db.scalars(select(MentorFeedbackAttachment)).all()) == []


def test_cannot_delete_others_attachment(client, bearer, trio):
    """学生不能删导师传的资料 —— 403 而非 404（他看得见，只是没权限）。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)
    aid = _upload(client, bearer, mentor, fid).json()["attachments"][0]["id"]

    resp = client.delete(DOWNLOAD.format(attachment_id=aid), headers=bearer(stu_a))
    assert resp.status_code == 403
    assert resp.json()["code"] == "ATTACHMENT_NOT_OWNER"


def test_outsider_delete_returns_404(client, bearer, db, trio):
    """无关的人删 → 404，连「这个附件存在」都不该让他知道。"""
    mentor, stu_a, _ = trio
    outer = _user(db, email="o@x.edu.cn", role=UserRole.member)
    fid = _make_feedback(client, bearer, mentor, stu_a)
    aid = _upload(client, bearer, mentor, fid).json()["attachments"][0]["id"]

    resp = client.delete(DOWNLOAD.format(attachment_id=aid), headers=bearer(outer))
    assert resp.status_code == 404


# ---------------- 列表与既有能力不回退 ----------------


def test_list_includes_attachments(client, bearer, trio):
    """列表接口要带附件，否则前端只看到一条光秃秃的留言。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)
    _upload(client, bearer, mentor, fid)

    resp = client.get(CREATE.format(student_id=stu_a.id), headers=bearer(mentor))
    assert resp.status_code == 200
    item = resp.json()["items"][0]
    assert len(item["attachments"]) == 1
    # 既有字段不能丢
    assert item["content"] == "方法部分补充熔池尺寸依据"
    assert item["status"] == "pending"


def test_inbox_includes_attachments(client, bearer, trio):
    """学生收件箱同样要带附件。"""
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)
    _upload(client, bearer, mentor, fid)

    resp = client.get(f"{BASE}/inbox", headers=bearer(stu_a))
    assert resp.status_code == 200
    assert len(resp.json()["items"][0]["attachments"]) == 1


def test_existing_feedback_without_attachments_still_works(client, bearer, trio, db):
    """没有附件的既有留言必须照常返回空列表，不能让前端崩。

    演示库里有 7 条历史留言，全部没有附件。
    """
    mentor, stu_a, _ = trio
    fid = _make_feedback(client, bearer, mentor, stu_a)

    resp = client.get(CREATE.format(student_id=stu_a.id), headers=bearer(mentor))
    item = resp.json()["items"][0]
    assert item["attachments"] == []

    # 数据层面也确认：附件表为空，但留言表有记录
    assert len(list(db.scalars(select(MentorFeedback)).all())) == 1
    assert list(db.scalars(select(MentorFeedbackAttachment)).all()) == []
    assert fid  # 用掉变量，避免 lint 抱怨
