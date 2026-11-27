"""导师工作台（菜单 #13）阶段 1：指定 / 解除导师的接口测试。

三条不能静默出错的约束：
1. **越权不能挂**：只有 admin 能指定导师，member 之间不能互相认领；
2. **导师必须「在编」**：账号不存在 / 未审核 / 角色不对都不行——
   把学生挂到一个登录不了的账号上，学生在导师工作台里就成了幽灵；
3. **清理失败不阻断**（阶段 2 的删除场景）在 test_experiment_figures.py
   已有同型用例，这里不重复。

角色模型：`UserRole.mentor` 是「导师」，`User.mentor_id` 表达「谁是谁的学生」。
导师保留学生端全部菜单（产品决策，2026-11-13），所以授角色走审核接口、
挂师生关系走本接口，两条链路职责分开。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.document import Document
from app.models.user import User, UserRole, UserStatus

ASSIGN = "/api/v1/admin/users/{user_id}/assign-mentor"


def _create_user(db, *, email: str, role: UserRole, status: UserStatus = UserStatus.approved):
    from app.models.user import User

    user = User(
        email=email,
        username=email.split("@")[0],
        full_name="测试用户",
        hashed_password="x",
        role=role.value,
        status=status.value,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def admin_user(db):
    return _create_user(db, email="mentoradmin@imut.edu.cn", role=UserRole.admin)


@pytest.fixture
def admin_bearer(admin_user, bearer):
    return bearer(admin_user)


def _assign(client, admin_bearer, user_id, mentor_id):
    return client.post(
        ASSIGN.format(user_id=user_id),
        json={"mentor_id": str(mentor_id) if mentor_id else None},
        headers=admin_bearer,
    )


# ---------------- 鉴权 ----------------


def test_assign_requires_admin(client, make_user, bearer, db):
    """member 自己（哪怕已审核）不能指定导师——师生关系必须由管理员维护。"""
    member = _create_user(db, email="self1@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="self2@imut.edu.cn", role=UserRole.mentor)

    r = client.post(
        ASSIGN.format(user_id=member.id),
        json={"mentor_id": str(mentor.id)},
        headers=bearer(member),
    )

    assert r.status_code in (401, 403)


# ---------------- 正常路径 ----------------


def test_assign_member_to_mentor(client, admin_bearer, db):
    from app.models.user import User

    student = _create_user(db, email="stu1@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="tutor1@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, student.id, mentor.id)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["role"] == "member", "指定导师不改变学生自己的角色"
    # 用 ORM 查而不是原生 SQL：sa.Uuid 在 SQLite 里存无连字符 hex，
    # 原生 SQL 参数传 str(uuid)（带连字符）永远查不到，断言会静默失效
    db.expire_all()
    assert db.get(User, student.id).mentor_id == mentor.id


def test_assign_admin_as_mentor_is_allowed(client, admin_bearer, db):
    """导师角色可以是 admin（一期 admin 兼任导师的演示路径）。"""
    student = _create_user(db, email="stu2@imut.edu.cn", role=UserRole.member)
    admin2 = _create_user(db, email="tutor2@imut.edu.cn", role=UserRole.admin)

    r = _assign(client, admin_bearer, student.id, admin2.id)

    assert r.status_code == 200


def test_assign_mentor_as_student_returns_409(client, admin_bearer, db):
    """导师不能被"指派导师"——目标账号必须是学生。

    原来只校验**导师一侧**的角色，不校验被指派者：管理员误把一位导师
    挂到另一位导师名下后，对方工作台会把他当学生列出来（幽灵学生）。
    2026-11-27 在 `assign_mentor` 补 `USER_NOT_STUDENT`，
    并在 `mentor_view._visible_students` 的两个分支统一限定 `role=member`。
    """
    mentor_a = _create_user(db, email="mA@imut.edu.cn", role=UserRole.mentor)
    mentor_b = _create_user(db, email="mB@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, mentor_a.id, mentor_b.id)

    assert r.status_code == 409
    assert r.json()["code"] == "USER_NOT_STUDENT"


def test_assign_admin_as_student_returns_409(client, admin_bearer, db):
    """管理员同样不能被指派导师（与上一条同源，防止分支只判 mentor）。"""
    admin2 = _create_user(db, email="a2@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="m3@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, admin2.id, mentor.id)

    assert r.status_code == 409
    assert r.json()["code"] == "USER_NOT_STUDENT"


def test_unbind_sets_null(client, admin_bearer, db):
    from app.models.user import User

    student = _create_user(db, email="stu3@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="tutor3@imut.edu.cn", role=UserRole.mentor)
    _assign(client, admin_bearer, student.id, mentor.id)

    r = _assign(client, admin_bearer, student.id, None)

    assert r.status_code == 200
    db.expire_all()
    assert db.get(User, student.id).mentor_id is None


# ---------------- 校验失败 ----------------


def test_assign_unknown_mentor_returns_404(client, admin_bearer, db):
    student = _create_user(db, email="stu4@imut.edu.cn", role=UserRole.member)

    r = _assign(client, admin_bearer, student.id, uuid.uuid4())

    assert r.status_code == 404
    assert r.json()["code"] == "MENTOR_NOT_FOUND"


def test_assign_unapproved_mentor_returns_409(client, admin_bearer, db):
    student = _create_user(db, email="stu5@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(
        db, email="tutor5@imut.edu.cn", role=UserRole.mentor, status=UserStatus.pending
    )

    r = _assign(client, admin_bearer, student.id, mentor.id)

    assert r.status_code == 409
    assert r.json()["code"] == "MENTOR_NOT_APPROVED"


def test_assign_member_as_mentor_returns_409(client, admin_bearer, db):
    """member 不能当导师——角色不对，挂上去的学生没人能看。"""
    student = _create_user(db, email="stu6@imut.edu.cn", role=UserRole.member)
    fake_mentor = _create_user(db, email="tutor6@imut.edu.cn", role=UserRole.member)

    r = _assign(client, admin_bearer, student.id, fake_mentor.id)

    assert r.status_code == 409
    assert r.json()["code"] == "MENTOR_INVALID_ROLE"


def test_assign_unknown_student_returns_404(client, admin_bearer, db):
    mentor = _create_user(db, email="tutor7@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, uuid.uuid4(), mentor.id)

    assert r.status_code == 404
    assert r.json()["code"] == "USER_NOT_FOUND"


def test_cannot_assign_self_as_mentor(client, admin_bearer, db):
    """「不能把自己设为自己的导师」现在由**角色约束**保证，不是靠一条独立判断。

    2026-11-27 补了「目标必须是 member」之后，这个场景在构造上就不可能了：
    目标要求 member，而导师要求 mentor/admin，同一个人不可能同时满足。
    所以 mentor 自指现在会被 `USER_NOT_STUDENT` 拦下（先于 MENTOR_IS_SELF 命中）。

    MENTOR_IS_SELF 那条判断仍保留在 `assign_mentor` 里作纵深防御 ——
    如果将来有人放宽角色约束，它还在。但它是**不可达分支**，
    不要再为它写"正向命中"的测试（写不出来）。
    """
    mentor = _create_user(db, email="stu7m@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, mentor.id, mentor.id)

    assert r.status_code == 409
    # 先被角色约束拦住，而不是 MENTOR_IS_SELF
    assert r.json()["code"] == "USER_NOT_STUDENT"


def test_assign_unapproved_student_returns_409(client, admin_bearer, db):
    """未通过审核的学生不能挂——否则导师工作台会出现登录不了的幽灵学生。"""
    mentor = _create_user(db, email="tutor8@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(
        db, email="stu8@imut.edu.cn", role=UserRole.member, status=UserStatus.pending
    )

    r = _assign(client, admin_bearer, student.id, mentor.id)

    assert r.status_code == 409
    assert r.json()["code"] == "USER_NOT_APPROVED"


def test_assign_writes_audit_log(client, admin_bearer, admin_user, db):
    from sqlalchemy import text as sql_text

    student = _create_user(db, email="stu9@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="tutor9@imut.edu.cn", role=UserRole.mentor)

    _assign(client, admin_bearer, student.id, mentor.id)

    count = db.execute(
        sql_text(
            "SELECT COUNT(*) FROM audit_logs "
            "WHERE action = 'user.assign_mentor' AND target_id = :tid"
        ),
        {"tid": str(student.id)},
    ).scalar()
    assert count >= 1, "师生关系变更是权限相关操作，必须留痕"


# ---------------- UserPublic 带 mentor_id（前端显示「当前导师」靠它） ----------------


def test_user_public_exposes_mentor_id(client, admin_bearer, db):
    """用户列表必须带 mentor_id，否则前端显示不出「当前导师是谁」。

    补这个字段的原因：管理端原来只有审核入口，没有分配导师的按钮
    （后端接口一直有，前端从不调用）。补按钮时就发现，响应里没有 mentor_id，
    分配完只能靠猜——列表那一行看不出改没改成功。
    """
    student = _create_user(db, email="stu-m1@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="tutor-m1@imut.edu.cn", role=UserRole.mentor)
    _assign(client, admin_bearer, student.id, mentor.id)

    r = client.get(
        "/api/v1/admin/users",
        params={"status": "approved", "page": 1, "page_size": 100},
        headers=admin_bearer,
    )

    assert r.status_code == 200, r.text
    items = r.json()["items"]
    row = next((u for u in items if u["id"] == str(student.id)), None)
    assert row is not None, "刚分配过导师的学生必须出现在已通过列表里"
    assert row["mentor_id"] == str(mentor.id)

    # 没有导师的用户返回 null 而不是缺键——前端靠 null 判断「未分配」
    other = _create_user(db, email="stu-m2@imut.edu.cn", role=UserRole.member)
    r = client.get(
        "/api/v1/admin/users",
        params={"status": "approved", "page": 1, "page_size": 100},
        headers=admin_bearer,
    )
    row2 = next(u for u in r.json()["items"] if u["id"] == str(other.id))
    assert row2["mentor_id"] is None


def test_assign_response_carries_updated_mentor_id(client, admin_bearer, db):
    """分配接口的响应体本身就是更新后的用户，前端用它就地刷新那一行。"""
    student = _create_user(db, email="stu-m3@imut.edu.cn", role=UserRole.member)
    mentor = _create_user(db, email="tutor-m3@imut.edu.cn", role=UserRole.mentor)

    r = _assign(client, admin_bearer, student.id, mentor.id)
    assert r.status_code == 200, r.text
    assert r.json()["mentor_id"] == str(mentor.id)

    r = _assign(client, admin_bearer, student.id, None)
    assert r.status_code == 200, r.text
    assert r.json()["mentor_id"] is None


# ==================== 阶段 2：导师数据接口 ====================

OVERVIEW = "/api/v1/admin/mentor/overview"
DETAIL = "/api/v1/admin/mentor/students/{student_id}"


def _create_document(db, owner, *, title: str):
    from app.models.document import Document

    doc = Document(
        title=title,
        source_type="manual",
        dedup_key=f"dedup-{uuid.uuid4().hex}",
        owner_id=owner.id,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _create_topic(db, owner, *, title: str):
    from app.models.research import TopicPlan

    plan = TopicPlan(
        owner_id=owner.id,
        batch_id=uuid.uuid4(),
        research_direction="激光熔覆",
        title=title,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def _create_experiment(db, owner, *, title: str):
    from app.models.experiment import ExperimentRecord

    rec = ExperimentRecord(title=title, owner_id=owner.id)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def _create_idea(db, owner, *, title: str):
    from app.models.idea import Idea

    row = Idea(owner_id=owner.id, title=title)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _create_paper(db, owner, *, title: str, status: str = "drafting"):
    from app.models.paper import PaperDraft

    row = PaperDraft(owner_id=owner.id, title=title, status=status)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _create_submission(db, owner, *, paper_title: str, status: str = "under_review"):
    from app.models.submission import SubmissionRecord

    row = SubmissionRecord(
        owner_id=owner.id, paper_title=paper_title, venue="投稿期刊", status=status
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _create_achievement(db, owner, *, title: str):
    from app.models.research import Achievement

    row = Achievement(owner_id=owner.id, title=title)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_overview_requires_mentor_or_admin_role(client, bearer, db):
    """member / guest 访问导师接口必须被拦（403）。

    这不是隐私泄露风险点（403 不区分「有无学生」），只是角色门槛。
    """
    member = _create_user(db, email="ov-member@imut.edu.cn", role=UserRole.member)

    r = client.get(OVERVIEW, headers=bearer(member))

    assert r.status_code == 403
    assert r.json()["code"] == "PERMISSION_DENIED"


def test_mentor_sees_only_own_students(client, bearer, db):
    """核心隔离：导师 A 只能看到自己名下学生，看不到导师 B 的。"""
    mentor_a = _create_user(db, email="tutor-a2@imut.edu.cn", role=UserRole.mentor)
    mentor_b = _create_user(db, email="tutor-b2@imut.edu.cn", role=UserRole.mentor)
    stu_a = _create_user(db, email="stu-a2@imut.edu.cn", role=UserRole.member)
    stu_b = _create_user(db, email="stu-b2@imut.edu.cn", role=UserRole.member)
    assert _assign(client, bearer(_create_user(db, email="adm2@imut.edu.cn", role=UserRole.admin)), stu_a.id, mentor_a.id).status_code == 200
    assert _assign(client, bearer(_create_user(db, email="adm3@imut.edu.cn", role=UserRole.admin)), stu_b.id, mentor_b.id).status_code == 200

    r = client.get(OVERVIEW, headers=bearer(mentor_a))

    assert r.status_code == 200, r.text
    students = r.json()["students"]
    ids = {s["id"] for s in students}
    assert str(stu_a.id) in ids, "自己名下的学生必须在"
    assert str(stu_b.id) not in ids, "别人的学生绝不能出现在列表里"


def test_overview_counts_match_records(client, bearer, db):
    """统计是真实 SQL 查询：学生删一条文献，数字同步减一。

    这是验收标准 4——「真实统计，不是快照」。
    """
    admin = _create_user(db, email="ov-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="ov-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="ov-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)

    _create_document(db, student, title="文献甲")
    _create_document(db, student, title="文献乙")
    _create_topic(db, student, title="选题丙")
    _create_experiment(db, student, title="实验丁")

    r = client.get(OVERVIEW, headers=bearer(mentor))
    row = next(s for s in r.json()["students"] if s["id"] == str(student.id))
    assert row["document_count"] == 2
    assert row["topic_count"] == 1
    assert row["experiment_count"] == 1
    assert row["last_activity_at"] is not None

    # 删一条文献（绕过接口直接删，聚焦统计的实时性）
    doc = db.scalars(
        select(Document).where(Document.title == "文献甲")
    ).one()
    db.delete(doc)
    db.commit()

    r2 = client.get(OVERVIEW, headers=bearer(mentor))
    row2 = next(s for s in r2.json()["students"] if s["id"] == str(student.id))
    assert row2["document_count"] == 1, "学生删了文献，导师看到的数字必须同步减一"


def test_admin_sees_all_members_but_not_guests(client, bearer, db):
    """admin 看全部已审核会员；guest 与未审核账号不出现。"""
    admin = _create_user(db, email="ov-adm2@imut.edu.cn", role=UserRole.admin)
    m1 = _create_user(db, email="ov-m1@imut.edu.cn", role=UserRole.member)
    m2 = _create_user(db, email="ov-m2@imut.edu.cn", role=UserRole.member)
    _create_user(db, email="ov-g@imut.edu.cn", role=UserRole.guest)
    _create_user(db, email="ov-p@imut.edu.cn", role=UserRole.member, status=UserStatus.pending)

    r = client.get(OVERVIEW, headers=bearer(admin))

    ids = {s["id"] for s in r.json()["students"]}
    assert str(m1.id) in ids and str(m2.id) in ids
    guest = db.scalars(
        select(User).where(User.email == "ov-g@imut.edu.cn")
    ).one()
    pending = db.scalars(
        select(User).where(User.email == "ov-p@imut.edu.cn")
    ).one()
    assert str(guest.id) not in ids
    assert str(pending.id) not in ids, "未审核账号不该出现在学生统计里"


def test_mentor_cannot_view_other_mentors_student(client, bearer, db):
    """越权一律 404，与「学生不存在」响应相同——不可通过枚举 id 探测。"""
    admin = _create_user(db, email="d-adm@imut.edu.cn", role=UserRole.admin)
    mentor_a = _create_user(db, email="d-ta@imut.edu.cn", role=UserRole.mentor)
    mentor_b = _create_user(db, email="d-tb@imut.edu.cn", role=UserRole.mentor)
    stu_b = _create_user(db, email="d-sb@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), stu_b.id, mentor_b.id)

    r = client.get(DETAIL.format(student_id=stu_b.id), headers=bearer(mentor_a))

    assert r.status_code == 404, "导师 A 查导师 B 的学生必须 404"
    assert r.json()["code"] == "STUDENT_NOT_FOUND"

    # 对照：同一个 id 根本不存在时，响应必须一字不差
    r2 = client.get(DETAIL.format(student_id=uuid.uuid4()), headers=bearer(mentor_a))
    assert r2.status_code == 404
    assert r2.json() == r.json(), "越权与不存在的响应体必须一致，否则可探测"


def test_detail_returns_recent_titles_not_content(client, bearer, db):
    """明细只有标题与时间，不泄露摘要/正文/参数值。"""
    admin = _create_user(db, email="dt-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="dt-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="dt-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)

    _create_document(db, student, title="机密文献标题")
    _create_experiment(db, student, title="保密实验标题")

    r = client.get(DETAIL.format(student_id=student.id), headers=bearer(mentor))

    assert r.status_code == 200, r.text
    body = r.json()
    doc_titles = [d["title"] for d in body["recent_documents"]]
    exp_titles = [e["title"] for e in body["recent_experiments"]]
    assert "机密文献标题" in doc_titles
    assert "保密实验标题" in exp_titles
    # 明细条目不允许带正文类字段
    raw = r.text
    for forbidden in ("abstract", "content", "metrics", "summary", "evidence"):
        assert f'"{forbidden}"' not in raw, f"明细响应不允许包含 {forbidden} 字段"


def test_mentor_view_does_not_grant_content_access(client, bearer, db):
    """导师看得到学生统计，但拿不到学生文献的正文——get_visible 语义未被放宽。

    这是阶段 2 最重要的安全断言：统计视图与内容访问是两条独立的授权链。
    """
    admin = _create_user(db, email="gc-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="gc-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="gc-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)
    doc = _create_document(db, student, title="学生的私人文献")

    # 导师直接取这篇文献的内容接口（文档详情）——必须拿不到
    r = client.get(f"/api/v1/library/documents/{doc.id}", headers=bearer(mentor))

    assert r.status_code in (403, 404), (
        "导师不能因为能看统计，就读到学生文献的内容/详情"
    )


def test_overview_exposes_pipeline_counts(client, bearer, db):
    """8 段流水线需要的 4 个计数 + 2 个待办计数（P5-㉖）。

    导师端要对每个学生画「检索→选题→文献处理→IDR→实验→论文→投稿→成果」，
    原来只有文献/选题/实验三个数，后四段只能显示成"全是未开始"——
    那比不显示更误导。这条钉住新增的四个总数。
    """
    admin = _create_user(db, email="pipe-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="pipe-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="pipe-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)

    _create_idea(db, student, title="IDR 甲")
    _create_idea(db, student, title="IDR 乙")
    _create_paper(db, student, title="论文草稿", status="drafting")
    _create_paper(db, student, title="已投论文", status="submitted")
    _create_submission(db, student, paper_title="在审稿", status="under_review")
    _create_submission(db, student, paper_title="已录用稿", status="accepted")
    _create_achievement(db, student, title="成果甲")

    r = client.get(OVERVIEW, headers=bearer(mentor))
    row = next(s for s in r.json()["students"] if s["id"] == str(student.id))

    assert row["idea_count"] == 2
    assert row["paper_count"] == 2, "论文总数含所有状态"
    assert row["submission_count"] == 2
    assert row["achievement_count"] == 1


def test_overview_pending_counts_exclude_finished(client, bearer, db):
    """「待办」徽标只算还没结束的，否则已完成的事会一直挂着催。

    - draft_paper_count 只数 drafting（submitted 的不算"还没定稿"）
    - pending_submission_count 不含 accepted / rejected（已结束，不该继续催）
    """
    admin = _create_user(db, email="pend-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="pend-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="pend-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)

    _create_paper(db, student, title="草稿一", status="drafting")
    _create_paper(db, student, title="草稿二", status="drafting")
    _create_paper(db, student, title="已投", status="submitted")

    _create_submission(db, student, paper_title="外审中", status="under_review")
    _create_submission(db, student, paper_title="大修", status="major_revision")
    _create_submission(db, student, paper_title="已录用", status="accepted")
    _create_submission(db, student, paper_title="已拒", status="rejected")

    r = client.get(OVERVIEW, headers=bearer(mentor))
    row = next(s for s in r.json()["students"] if s["id"] == str(student.id))

    assert row["draft_paper_count"] == 2, "只数 drafting"
    assert row["pending_submission_count"] == 2, "under_review + major_revision，不含 accepted/rejected"


# ---------------- 停滞信号（B2） ----------------


def _parse(value: str):
    """把接口返回的 ISO 字符串解析成 naive datetime。

    接口里的时间戳没有时区标记（后端统一 UTC naive），直接字符串比较
    在毫秒位数不同时会错序，所以统一解析后再比。
    """
    from datetime import datetime

    return datetime.fromisoformat(value).replace(tzinfo=None)


def test_last_record_at_ignores_login(client, bearer, db):
    """`last_record_at` 只算产出记录，不含登录（B2 停滞预警的地基）。

    为什么需要第二个时钟：`last_activity_at` 把登录算作活动，
    于是「每天登录、一条记录不建」的学生显示为"活跃"—— 而那恰好是
    导师最该找的人。两个字段并存：前者答"在不在用"，后者答"有没有推进"。

    这条用例钉住三点：
    1. 只有登录、没有记录 → last_activity_at 有值，last_record_at 为 None；
    2. 建一条文献后 → last_record_at 有值，且不早于文献创建时间；
    3. 之后再登录一次（更新时间更晚）**不会**把 last_record_at 推后。
    """
    from app.models.user import utcnow

    admin = _create_user(db, email="rec-adm@imut.edu.cn", role=UserRole.admin)
    mentor = _create_user(db, email="rec-tutor@imut.edu.cn", role=UserRole.mentor)
    student = _create_user(db, email="rec-stu@imut.edu.cn", role=UserRole.member)
    _assign(client, bearer(admin), student.id, mentor.id)

    student.last_login_at = utcnow()
    db.commit()

    r = client.get(OVERVIEW, headers=bearer(mentor))
    row = next(s for s in r.json()["students"] if s["id"] == str(student.id))
    assert row["last_activity_at"] is not None, "登录过就算有活动"
    assert row["last_record_at"] is None, "只登录没产出，产出时钟必须是空 —— 不是 0，也不是登录时间"

    doc = _create_document(db, student, title="唯一一条产出")
    r2 = client.get(OVERVIEW, headers=bearer(mentor))
    row2 = next(s for s in r2.json()["students"] if s["id"] == str(student.id))
    assert row2["last_record_at"] is not None
    # 解析后比较，不比较字符串：接口返回的是 naive ISO，模型对象可能带 tzinfo
    assert _parse(row2["last_record_at"]) >= doc.created_at.replace(tzinfo=None)

    # 再登录一次：活动时间前进，产出时间不动
    student.last_login_at = utcnow()
    db.commit()
    r3 = client.get(OVERVIEW, headers=bearer(mentor))
    row3 = next(s for s in r3.json()["students"] if s["id"] == str(student.id))
    assert row3["last_record_at"] == row2["last_record_at"], "登录不该推进产出时钟"
