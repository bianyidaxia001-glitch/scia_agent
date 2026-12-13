"""机构生命周期测试（M3-3）：导出与删除闭环。

## 这组用例守的是「不可逆操作」的四件事

1. **导出不串机构** —— 导 A 校不能带上 B 校的行
2. **备份先于删除** —— 备份写失败时必须一行都不删
3. **删干净** —— 删完孤儿复扫 0（这是「不看代码只看结果」的验收器）
4. **删对了范围** —— A 校删完，B 校数据必须完好

第 3 条最要紧。删除逻辑是按 `Base.metadata` 动态推导的（60 张表 95 个外键），
动态的好处是加新表不用改代码，坏处是**推导错了也不会编译报错** ——
只能靠「删完扫一遍有没有孤儿」来发现。

## 为什么这些用例都要自己造第二个机构

默认机构（迁移 `0053` 建的）不能删 —— `purge_organization` 会拒绝。
所以凡是测删除的用例都必须 `make_org()` 造一所，删它。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.document import Document
from app.models.organization import Organization
from app.models.audit import AuditLog
from app.models.user import User, UserRole
from app.services import org_lifecycle

ORG_ADMIN_API = "/api/v1/admin/organizations"


def _make_doc(db, owner, title: str, **kwargs) -> Document:
    """造一篇最小可用的文献。

    `dedup_key` / `title_key` 必填（唯一约束），其余检索用列给空值即可 ——
    本组用例验的是「删得干净」，不是「搜得到」。
    """
    doc = Document(
        title=title,
        authors=[],
        authors_text="",
        keywords=[],
        keywords_text="",
        tags=[],
        tags_text="",
        owner_id=owner.id,
        visibility=kwargs.pop("visibility", "private"),
        source_type="manual",
        dedup_key=kwargs.pop("dedup_key", f"k-{uuid.uuid4().hex}"),
        title_key=kwargs.pop("title_key", f"t-{uuid.uuid4().hex}"),
        **kwargs,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def _backups() -> list[Path]:
    root = get_settings().storage_dir_path / org_lifecycle.BACKUP_SUBDIR
    return sorted(root.glob("*.json")) if root.is_dir() else []


# ---------------------------------------------------------------------------
# 表登记自检（防「加了新表忘了登记」）
# ---------------------------------------------------------------------------


def test_every_ownerless_table_is_registered() -> None:
    """所有「既无 owner 列又无外键」的表都必须在 `UNREACHABLE_TABLES` 里登记。

    这条是给未来的人看的：加了一张无主表（例如缓存表、日志表）而没登记，
    它会在 purge 时被静默跳过 —— 数据永远留着，而没人知道。
    """
    missing = org_lifecycle.assert_reachable_tables_registered()
    assert not missing, (
        f"这些表既无 owner 列也无外键，purge 时会漏掉且不报警：{missing}。"
        "请在 services/org_lifecycle.py 的 UNREACHABLE_TABLES 里登记，写清为什么不删。"
    )


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


def test_export_contains_only_that_org(db, make_user, make_org) -> None:
    """导 A 校不能带上 B 校的任何一行。"""
    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")
    user_a = make_user(email="a@a.edu.cn", username="ua", org_id=org_a.id)
    user_b = make_user(email="b@b.edu.cn", username="ub", org_id=org_b.id)

    _make_doc(db, user_a, "A 校的文献")
    _make_doc(db, user_b, "B 校的文献")

    payload = org_lifecycle.export_org(db, org_a)

    assert payload["organization"]["name"] == "A 大学"
    titles = [row["title"] for row in payload["tables"].get("documents", [])]
    assert "A 校的文献" in titles
    assert "B 校的文献" not in titles, "导 A 校却带上了 B 校的文献 —— 导出面越权"

    # users 也要按机构过滤（否则备份里会带别人的账号）
    emails = [row["email"] for row in payload["tables"].get("users", [])]
    assert "a@a.edu.cn" in emails
    assert "b@b.edu.cn" not in emails


def test_export_excludes_audit_logs(db, make_user, make_org) -> None:
    """审计日志不进导出。

    它不是机构业务数据，而是系统的审计记录 —— 导出它等于把
    「谁在什么时候做了什么」交给被审计方。
    """
    org = make_org(name="A 大学", slug="a")
    make_user(email="a@a.edu.cn", username="ua", org_id=org.id)

    payload = org_lifecycle.export_org(db, org)
    assert "audit_logs" not in payload["tables"]


def test_export_excludes_derived_columns(db, make_user, make_org) -> None:
    """派生列（`text_search` 等）不进导出：能从别的列重算，带上只让备份难核对。"""
    org = make_org(name="A 大学", slug="a")
    user = make_user(email="a@a.edu.cn", username="ua", org_id=org.id)
    _make_doc(db, user, "有派生列的文献")

    payload = org_lifecycle.export_org(db, org)
    doc = payload["tables"]["documents"][0]
    for col in org_lifecycle.DERIVED_COLUMNS:
        assert col not in doc, f"导出里出现了派生列 {col}"


def test_export_api_requires_super_admin(client, make_user, make_org, bearer) -> None:
    """校管不能导出（更不能删）—— 校管删自己所在学校等于让客户自己拆库。"""
    org = make_org(name="A 大学", slug="a")
    org_admin = make_user(
        email="oa@a.edu.cn", username="oa", role=UserRole.org_admin, org_id=org.id
    )
    resp = client.get(f"{ORG_ADMIN_API}/{org.id}/export", headers=bearer(org_admin))
    assert resp.status_code == 403, resp.text


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


def test_purge_removes_everything_and_leaves_other_org_intact(
    db, make_user, make_org
) -> None:
    """删 A 校：A 校数据全没、B 校完好、孤儿 0。"""
    org_a = make_org(name="A 大学", slug="a")
    org_b = make_org(name="B 大学", slug="b")
    user_a = make_user(email="a@a.edu.cn", username="ua", org_id=org_a.id)
    user_b = make_user(email="b@b.edu.cn", username="ub", org_id=org_b.id)

    doc_a = _make_doc(db, user_a, "A 校的文献")
    doc_b = _make_doc(db, user_b, "B 校的文献")
    # id 先取出来：`expire_all()` 之后访问已删对象的属性会抛
    # `ObjectDeletedError`（对象过期了，ORM 去库里刷，行已不存在）
    doc_a_id, doc_b_id = doc_a.id, doc_b.id

    report = org_lifecycle.purge_org(db, org_a)

    assert report["deleted"]["documents"] == 1
    assert report["deleted"]["users"] == 1
    assert report["deleted"]["organizations"] == 1

    # **必须先 expire_all**：`purge_org` 用的是 Core 的 `delete()`（绕开 ORM），
    # identity map 里仍留着已删对象，`db.get()` 会直接返回缓存副本而不发 SQL。
    # 2026-12-13 踩过：不加这句，删成功了断言也会失败（看到的是幽灵对象）。
    db.expire_all()

    # A 校彻底消失
    assert db.get(Document, doc_a_id) is None
    assert db.scalars(select(User).where(User.org_id == org_a.id)).all() == []

    # B 校完好
    assert db.get(Document, doc_b_id) is not None

    # 孤儿复扫（不看代码只看结果）
    assert org_lifecycle.find_orphans(db) == []


def test_purge_writes_backup_before_deleting(db, make_user, make_org) -> None:
    """备份文件必须存在、可解析、且含被删的数据。"""
    org = make_org(name="要删的大学", slug="del")
    user = make_user(email="d@d.edu.cn", username="ud", org_id=org.id)
    _make_doc(db, user, "备份里应该有这篇")

    before = {p.name for p in _backups()}
    report = org_lifecycle.purge_org(db, org)
    new = [p for p in _backups() if p.name not in before]

    assert len(new) == 1, f"没有产生新备份文件，报告说备份在 {report['backup_file']}"
    payload = json.loads(new[0].read_text(encoding="utf-8"))
    assert payload["organization"]["name"] == "要删的大学"
    titles = [row["title"] for row in payload["tables"]["documents"]]
    assert "备份里应该有这篇" in titles, "备份里没有要删的数据 —— 这个备份等于没用"


def test_purge_aborts_when_backup_fails(db, make_user, make_org, monkeypatch) -> None:
    """**备份写不成功就一行都不删。**

    这是本模块最重要的一条：不可逆操作必须先有退路。
    构造方式：让 `_backup_path` 返回一个不可能写入的路径
    （父级是文件而不是目录）。
    """
    org = make_org(name="A 大学", slug="a")
    user = make_user(email="a@a.edu.cn", username="ua", org_id=org.id)
    doc = _make_doc(db, user, "不该被删的文献")

    blocker = get_settings().storage_dir_path / "blocker-file"
    blocker.write_text("我是文件，不是目录", encoding="utf-8")
    monkeypatch.setattr(
        org_lifecycle, "_backup_path", lambda _org: blocker / "sub" / "backup.json"
    )

    with pytest.raises(ApiError) as exc:
        org_lifecycle.purge_org(db, org)

    assert exc.value.code == "PURGE_BACKUP_FAILED"
    # 数据一行都没动
    db.expire_all()
    assert db.get(Document, doc.id) is not None, "备份失败却删了数据 —— 不可逆操作没有退路"
    assert db.get(User, user.id) is not None


def test_purge_confirm_name_mismatch_deletes_nothing(
    client, db, make_user, make_org, bearer
) -> None:
    """确认名不匹配 → 400，且一行都没删。"""
    admin = make_user(email="root@imut.edu.cn", username="root", role=UserRole.admin)
    org = make_org(name="内蒙古财经大学职业学院", slug="vc")
    make_user(email="v@v.edu.cn", username="uv", org_id=org.id)

    resp = client.post(
        f"{ORG_ADMIN_API}/{org.id}/purge",
        headers=bearer(admin),
        json={"confirm_name": "内蒙古财经大学"},  # 少两个字
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "PURGE_CONFIRM_MISMATCH"
    assert db.get(type(org), org.id) is not None, "确认名不匹配却把机构删了"


def test_purge_default_org_is_refused(client, db, make_user, make_org, bearer) -> None:
    """默认机构不能删：删了新注册用户会落到一个不存在的机构里。"""
    admin = make_user(email="root@imut.edu.cn", username="root", role=UserRole.admin)
    default = db.scalars(select(Organization).where(Organization.is_default.is_(True))).first()
    assert default is not None, "测试库没有默认机构 —— conftest 的 _seed_default_org 没生效"

    resp = client.post(
        f"{ORG_ADMIN_API}/{default.id}/purge",
        headers=bearer(admin),
        json={"confirm_name": default.name},
    )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "PURGE_DEFAULT_ORG"


def test_purge_via_api_succeeds_and_audits(
    client, db, make_user, make_org, bearer
) -> None:
    """走完整 HTTP 路径删一个机构，并核对审计日志留了一条。"""
    admin = make_user(email="root@imut.edu.cn", username="root", role=UserRole.admin)
    org = make_org(name="临时大学", slug="tmp")
    user = make_user(email="t@tmp.edu.cn", username="utmp", org_id=org.id)
    _make_doc(db, user, "临时大学的文献")

    resp = client.post(
        f"{ORG_ADMIN_API}/{org.id}/purge",
        headers=bearer(admin),
        json={"confirm_name": "临时大学"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["deleted"]["documents"] == 1
    assert Path(body["backup_file"]).is_file(), (
        "接口返回的备份文件不存在 —— 备份路径与真实写入路径不一致"
    )

    n = db.execute(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "organization.purge"
        )
    ).scalar_one()
    assert n >= 1, "purge 没有留审计 —— 业务数据已删，这条日志是唯一的「删过」凭证"


def test_list_organizations_shows_counts(client, db, make_user, make_org, bearer) -> None:
    """机构列表要带用户数与文献数（管理页唯一的判断依据）。"""
    admin = make_user(email="root@imut.edu.cn", username="root", role=UserRole.admin)
    org = make_org(name="统计大学", slug="stat")
    u1 = make_user(email="s1@s.edu.cn", username="us1", org_id=org.id)
    make_user(email="s2@s.edu.cn", username="us2", org_id=org.id)
    _make_doc(db, u1, "统计大学的文献一")
    _make_doc(db, u1, "统计大学的文献二")

    resp = client.get(ORG_ADMIN_API, headers=bearer(admin))
    assert resp.status_code == 200, resp.text
    rows = {o["name"]: o for o in resp.json()["items"]}
    assert rows["统计大学"]["user_count"] == 2
    assert rows["统计大学"]["document_count"] == 2
