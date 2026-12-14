"""导师留言接口测试（UI-05 导师与学生交互）。

守的六条不变量：

1. **只有导师/管理员能写** —— 学生给自己写留言必须 403；
2. **只能写给自己名下的学生** —— 越权写别人的学生 404，不是 403（不泄露存在性）；
3. **收件箱只返回自己的** —— 学生 A 看不到学生 B 的留言；
4. **只有收件人能改状态** —— 导师不能替学生点「已办」，别的学生也改不了；
5. **已读 ≠ 已办** —— `read_at` 与 `status` 两个字段独立演进；
6. **标记已读不会误伤别人的留言** —— 传别人的 id 进来也只影响自己的。

第 2、4 条用「404 而非 403」是因为本项目一贯的越权口径：
响应要和「记录不存在」完全一致，否则可以用 id 枚举探测。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.mentor_feedback import MentorFeedback
from app.models.user import User, UserRole, UserStatus

CREATE = "/api/v1/mentor/students/{student_id}/feedback"
LIST = "/api/v1/mentor/students/{student_id}/feedback"
INBOX = "/api/v1/mentor/inbox"
READ_ALL = "/api/v1/mentor/inbox/read-all"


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
    mentor = _user(db, email="mentor@x.edu.cn", role=UserRole.mentor)
    stu_a = _user(db, email="a@x.edu.cn", role=UserRole.member, mentor_id=mentor.id)
    stu_b = _user(db, email="b@x.edu.cn", role=UserRole.member, mentor_id=mentor.id)
    return mentor, stu_a, stu_b


def _create(client, bearer, mentor, student_id, content="把实验部分补上", kind="task"):
    return client.post(
        CREATE.format(student_id=student_id),
        json={"content": content, "kind": kind},
        headers=bearer(mentor),
    )


# ---------------- 写留言 ----------------


def test_mentor_can_write_to_own_student(client, bearer, trio):
    mentor, stu_a, _ = trio
    resp = _create(client, bearer, mentor, stu_a.id)
    assert resp.status_code == 201 or resp.status_code == 200
    body = resp.json()
    assert body["content"] == "把实验部分补上"
    assert body["kind"] == "task"
    assert body["status"] == "pending"
    assert body["read_at"] is None
    assert body["student_id"] == str(stu_a.id)
    assert body["mentor_name"] == "mentor"


def test_member_cannot_write(client, bearer, trio):
    _, stu_a, stu_b = trio
    resp = _create(client, bearer, stu_a, stu_b.id)
    assert resp.status_code == 403
    assert resp.json()["code"] == "PERMISSION_DENIED"


def test_mentor_cannot_write_to_other_mentors_student(client, bearer, db, trio):
    _, stu_a, _ = trio
    intruder = _user(db, email="m2@x.edu.cn", role=UserRole.mentor)
    # 404 而不是 403：不能让 intruder 探出 stu_a 是否存在
    resp = _create(client, bearer, intruder, stu_a.id)
    assert resp.status_code == 404
    assert resp.json()["code"] == "STUDENT_NOT_FOUND"
    # 而且真的没写进去
    assert db.scalar(select(MentorFeedback)) is None


def test_admin_can_write_to_any_member(client, bearer, db, trio):
    _, stu_a, _ = trio
    admin = _user(db, email="admin@x.edu.cn", role=UserRole.admin)
    resp = _create(client, bearer, admin, stu_a.id)
    assert resp.status_code in (200, 201)


def test_blank_content_rejected(client, bearer, trio):
    mentor, stu_a, _ = trio
    resp = client.post(
        CREATE.format(student_id=stu_a.id),
        json={"content": "   ", "kind": "advice"},
        headers=bearer(mentor),
    )
    assert resp.status_code == 422


def test_create_writes_audit_log(client, bearer, db, trio):
    mentor, stu_a, _ = trio
    _create(client, bearer, mentor, stu_a.id)
    actions = [row.action for row in db.scalars(select(AuditLog)).all()]
    assert "mentor.feedback.create" in actions


# ---------------- 收件箱 ----------------


def test_inbox_only_returns_own_feedback(client, bearer, trio):
    mentor, stu_a, stu_b = trio
    _create(client, bearer, mentor, stu_a.id, content="给 A 的")
    _create(client, bearer, mentor, stu_b.id, content="给 B 的")

    a_box = client.get(INBOX, headers=bearer(stu_a)).json()
    assert a_box["total"] == 1
    assert a_box["items"][0]["content"] == "给 A 的"
    assert a_box["unread"] == 1
    assert a_box["pending"] == 1

    b_box = client.get(INBOX, headers=bearer(stu_b)).json()
    assert b_box["total"] == 1
    assert b_box["items"][0]["content"] == "给 B 的"


def test_inbox_empty_for_unrelated_member(client, bearer, db, trio):
    mentor, stu_a, _ = trio
    _create(client, bearer, mentor, stu_a.id)
    outsider = _user(db, email="c@x.edu.cn", role=UserRole.member)
    assert client.get(INBOX, headers=bearer(outsider)).json()["total"] == 0


def test_mentor_list_sees_all_mentors_notes_on_student(client, bearer, db, trio):
    """换过导师后，新导师也要能看到历史留言——否则前一个导师说过什么会消失。"""
    mentor, stu_a, _ = trio
    _create(client, bearer, mentor, stu_a.id, content="旧导师的话")

    new_mentor = _user(db, email="m3@x.edu.cn", role=UserRole.mentor)
    stu_a.mentor_id = new_mentor.id
    db.commit()

    resp = client.get(LIST.format(student_id=stu_a.id), headers=bearer(new_mentor))
    assert resp.status_code == 200
    assert resp.json()["items"][0]["content"] == "旧导师的话"


# ---------------- 回执 ----------------


def test_student_marks_read_then_done(client, bearer, db, trio):
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]

    # 只标已读：status 仍是 pending
    resp = client.patch(f"{INBOX}/{fid}", json={"read": True}, headers=bearer(stu_a))
    assert resp.status_code == 200
    assert resp.json()["read_at"] is not None
    assert resp.json()["status"] == "pending"

    # 再标已办：done_at 落库
    resp = client.patch(f"{INBOX}/{fid}", json={"status": "done"}, headers=bearer(stu_a))
    assert resp.json()["status"] == "done"
    assert resp.json()["done_at"] is not None

    box = client.get(INBOX, headers=bearer(stu_a)).json()
    assert box["pending"] == 0


def test_mentor_cannot_mark_student_feedback_done(client, bearer, trio):
    """导师不能替学生点已办——否则「学生做完了」这件事就失去证据。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    resp = client.patch(f"{INBOX}/{fid}", json={"status": "done"}, headers=bearer(mentor))
    assert resp.status_code == 404
    assert resp.json()["code"] == "FEEDBACK_NOT_FOUND"


def test_other_student_cannot_modify(client, bearer, trio):
    mentor, stu_a, stu_b = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    resp = client.patch(f"{INBOX}/{fid}", json={"status": "done"}, headers=bearer(stu_b))
    assert resp.status_code == 404


def test_read_all_only_touches_own(client, bearer, db, trio):
    mentor, stu_a, stu_b = trio
    fid_a = _create(client, bearer, mentor, stu_a.id).json()["id"]
    fid_b = _create(client, bearer, mentor, stu_b.id).json()["id"]

    # A 打开收件箱，且故意把 B 的 id 也塞进来试图越权
    resp = client.post(f"{READ_ALL}?ids={fid_a}&ids={fid_b}", headers=bearer(stu_a))
    assert resp.status_code == 200
    assert resp.json()["updated"] == 1

    rows = {str(r.id): r for r in db.scalars(select(MentorFeedback)).all()}
    assert rows[fid_a].read_at is not None
    assert rows[fid_b].read_at is None  # B 的没被动


def test_read_all_is_idempotent(client, bearer, trio):
    mentor, stu_a, _ = trio
    _create(client, bearer, mentor, stu_a.id)
    first = client.post(READ_ALL, headers=bearer(stu_a)).json()["updated"]
    second = client.post(READ_ALL, headers=bearer(stu_a)).json()["updated"]
    assert first == 1
    assert second == 0  # 再次调用不再重复计数


def test_nonexistent_feedback_returns_404(client, bearer, trio):
    _, stu_a, _ = trio
    resp = client.patch(f"{INBOX}/{uuid.uuid4()}", json={"read": True}, headers=bearer(stu_a))
    assert resp.status_code == 404


# ============================================================
# 学生回复（2026-11-15）
#
# 需求方 11.13 原话：「导师和学生之间还要做这个沟通」。
# 原先只有「导师写 → 学生标已办」，是单向通知。这组用例钉住双向：
# 只有收件人能回、回复不改变 status、传空是撤回、审核留痕。
# ============================================================

REPLY = "/api/v1/mentor/inbox/{feedback_id}/reply"


def _reply(client, bearer, student, feedback_id, content):
    return client.post(
        REPLY.format(feedback_id=feedback_id),
        json={"content": content},
        headers=bearer(student),
    )


def test_student_can_reply(client, bearer, trio):
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]

    resp = _reply(client, bearer, stu_a, fid, "熔池尺寸的公式在文献[3]第 4 节，我补上")
    assert resp.status_code == 200
    body = resp.json()
    assert body["student_reply"] == "熔池尺寸的公式在文献[3]第 4 节，我补上"
    assert body["replied_at"] is not None


def test_reply_does_not_change_status(client, bearer, trio):
    """回一句不等于办完。

    学生可能回「这个我做不了，需要您提供数据」，此时留言仍应是待办。
    若回复顺手置 done，就把「说明困难」变成了「假装完成」。
    """
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]

    body = _reply(client, bearer, stu_a, fid, "这需要您先给我原始数据").json()
    assert body["status"] == "pending"
    assert body["done_at"] is None


def test_reply_is_visible_to_mentor(client, bearer, trio):
    """导师侧拉同一学生的留言列表时，必须能看到回复。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    _reply(client, bearer, stu_a, fid, "已按您说的补到 6 组")

    listing = client.get(LIST.format(student_id=stu_a.id), headers=bearer(mentor)).json()
    target = next(item for item in listing["items"] if item["id"] == fid)
    assert target["student_reply"] == "已按您说的补到 6 组"


def test_reply_is_visible_in_own_inbox(client, bearer, trio):
    """学生自己重新打开收件箱也要能看到自己那句（刷新后不能消失）。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    _reply(client, bearer, stu_a, fid, "收到")

    listing = client.get(INBOX, headers=bearer(stu_a)).json()
    target = next(item for item in listing["items"] if item["id"] == fid)
    assert target["student_reply"] == "收到"


def test_other_student_cannot_reply(client, bearer, trio):
    """越权回复一律 404，与其他写路径口径一致（不泄露留言是否存在）。"""
    mentor, stu_a, stu_b = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]

    resp = _reply(client, bearer, stu_b, fid, "我替他回一句")
    assert resp.status_code == 404
    assert resp.json()["code"] == "FEEDBACK_NOT_FOUND"

    # 而且真的没写进去
    items = {item["id"]: item for item in client.get(INBOX, headers=bearer(stu_a)).json()["items"]}
    assert fid in items
    assert items[fid]["student_reply"] is None


def test_mentor_cannot_reply_on_behalf_of_student(client, bearer, trio):
    """导师也不能替学生回——那等于自问自答。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]

    resp = _reply(client, bearer, mentor, fid, "我自己回")
    assert resp.status_code == 404


def test_empty_reply_clears_it(client, bearer, trio):
    """传空内容 = 撤回回复，且 replied_at 一起清掉，不留孤儿时间戳。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    _reply(client, bearer, stu_a, fid, "先回一句")

    body = _reply(client, bearer, stu_a, fid, "   ").json()
    assert body["student_reply"] is None
    assert body["replied_at"] is None


def test_reply_overwrites_previous(client, bearer, trio):
    """改口：再回一次覆盖上一次，不追加成两条。"""
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    _reply(client, bearer, stu_a, fid, "第一次的说法")
    body = _reply(client, bearer, stu_a, fid, "改口：其实是另一件事").json()
    assert body["student_reply"] == "改口：其实是另一件事"


def test_reply_too_long_rejected(client, bearer, trio):
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    resp = _reply(client, bearer, stu_a, fid, "字" * 2001)
    assert resp.status_code == 422


def test_reply_writes_audit_log(client, bearer, db, trio):
    mentor, stu_a, _ = trio
    fid = _create(client, bearer, mentor, stu_a.id).json()["id"]
    _reply(client, bearer, stu_a, fid, "已读并处理")

    actions = [row.action for row in db.scalars(select(AuditLog)).all()]
    assert "mentor.feedback.reply" in actions


def test_reply_to_nonexistent_feedback_404(client, bearer, trio):
    _, stu_a, _ = trio
    resp = _reply(client, bearer, stu_a, uuid.uuid4(), "随便说句")
    assert resp.status_code == 404
