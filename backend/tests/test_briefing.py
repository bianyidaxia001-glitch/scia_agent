"""简报生成、审核与投递的单元测试（FR1.4 / FR1.5）。
"""

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import ApiError
from app.models.audit import AuditLog
from app.models.brief import Brief, BriefDelivery, BriefItem, BriefPeriod, BriefStatus
from app.models.user import UserRole, UserStatus, utcnow
from app.services import briefing, delivery, scheduler

pytestmark = pytest.mark.usefixtures("db")


def _actions(db) -> list[str]:
    db.expire_all()
    return [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()]


# --------------------------------------------------------------------------------------
# 生成（FR1.4）
# --------------------------------------------------------------------------------------


def test_generate_brief_selects_hits_by_score_and_sorts(db, make_user, seed_search_hits) -> None:
    """生成简报：按相关性倒序选取命中，条目字段完整（标题/作者/来源/摘要/评分/理由/链接）。"""
    user = make_user(email="member@imut.edu.cn")
    _group, _run, _hits = seed_search_hits(owner=user, count=3, top_score=0.9)

    brief = briefing.generate_brief(db, actor=user, lookback_hours=24, min_score=0.5)

    assert brief.status == BriefStatus.draft.value
    assert brief.items_count == 3
    assert brief.top_score == 0.9
    assert brief.generation_ms is not None and brief.generation_ms < 600_000
    assert "文献简报" in brief.title

    items = db.scalars(
        select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
    ).all()
    assert [item.rank for item in items] == [1, 2, 3]
    assert [item.relevance_score for item in items] == [0.9, 0.8, 0.7]

    first = items[0]
    assert first.title.startswith("激光增材制造文献")
    assert first.authors == ["San Zhang"]
    assert first.venue == "Additive Manufacturing"
    assert first.year == 2024
    assert first.doi is not None
    assert first.url is not None
    assert first.abstract_snippet == "第 0 篇的摘要内容"
    assert first.recommend_reason is not None and "命中" in first.recommend_reason
    assert "brief.generate" in _actions(db)


def test_abstract_snippet_strips_html_before_truncating(db, make_user, seed_search_hits) -> None:
    """摘要若是 HTML，简报里存的必须是**纯文本**，不能是标签本身。

    ## 这条挡的是什么（2026-12-07 实拍发现）

    同一批数据在 `/briefs` 详情的「摘要」列里显示成
    `&lt;div class=&quot;section abstract&quot;&gt;…` —— 因为：
      ① 部分文献的 `abstract` 是从 Crossref / MDPI 抓来的原始 HTML
      ② `briefing` 原来写的是 `(abstract or "")[:300]`，直接切片
      ③ 前端用 `{{ }}` 插值（会转义），于是标签原样显示给用户

    顺序很关键：**先转纯文本、再截断**。反过来会让 300 字正好切在标签中间，
    去掉标签后剩下半截单词。

    演示库 199 篇里有 1 篇是这种（`test` 里造一份，不依赖数据库里碰运气）。
    """
    user = make_user(email="member@imut.edu.cn")
    _group, _run, hits = seed_search_hits(owner=user, count=1, top_score=0.9)

    html_abstract = (
        '<div class="section abstract"><div class="title">Abstract</div>'
        "<p>An innovative multi-ring inert gas shielding system &amp; its effect "
        "on oxygen isolation for laser direct deposition.</p></div>"
    )
    hits[0].abstract = html_abstract
    db.commit()

    brief = briefing.generate_brief(db, actor=user, lookback_hours=24, min_score=0.5)
    item = db.scalars(select(BriefItem).where(BriefItem.brief_id == brief.id)).one()

    assert item.abstract_snippet is not None
    # 核心断言：不能残留任何标签或实体
    assert "<" not in item.abstract_snippet, item.abstract_snippet
    assert "&amp;" not in item.abstract_snippet, item.abstract_snippet
    assert "section abstract" not in item.abstract_snippet
    # 正文要留下来
    assert "multi-ring inert gas shielding" in item.abstract_snippet


def test_abstract_snippet_truncates_after_stripping(db, make_user, seed_search_hits) -> None:
    """长 HTML 摘要：截断发生在去标签**之后**，长度按纯文本算。

    先截断再去标签的写法会让长度不守恒 —— 300 个字符里可能只有 120 个字是正文，
    用户看到一句半截话。
    """
    user = make_user(email="member@imut.edu.cn")
    _group, _run, hits = seed_search_hits(owner=user, count=1, top_score=0.9)

    body = "正文内容" * 200  # 800 个汉字
    hits[0].abstract = f'<div class="section abstract"><p>{body}</p></div>'
    db.commit()

    brief = briefing.generate_brief(db, actor=user, lookback_hours=24, min_score=0.5)
    item = db.scalars(select(BriefItem).where(BriefItem.brief_id == brief.id)).one()

    assert item.abstract_snippet is not None
    assert len(item.abstract_snippet) == briefing.SNIPPET_LENGTH
    assert "<" not in item.abstract_snippet


def test_generate_brief_deduplicates_same_paper_across_sources(db, make_user, seed_search_hits) -> None:
    """同一篇文献在多个源出现时只保留得分最高的一条。"""
    user = make_user(email="member@imut.edu.cn")
    _group, run, hits = seed_search_hits(owner=user, count=2, top_score=0.9)
    # 造一条同 dedup_key 但得分更低的重复命中
    from app.models.search import SearchHit

    db.add(
        SearchHit(
            run_id=run.id,
            group_id=hits[0].group_id,
            source="arxiv",
            external_id="dup-1",
            title="激光增材制造文献 0（重复副本）",
            authors=[],
            relevance_score=0.6,
            dedup_key=hits[0].dedup_key,
            library_duplicate=False,
            state="new",
        )
    )
    db.commit()

    brief = briefing.generate_brief(db, actor=user, min_score=0.5)

    assert brief.items_count == 2
    assert brief.top_score == 0.9


def test_generate_brief_requires_candidates(db, make_user) -> None:
    """没有达标命中时给出可操作的错误，而不是生成空简报。"""
    user = make_user(email="member@imut.edu.cn")

    with pytest.raises(ApiError) as excinfo:
        briefing.generate_brief(db, actor=user)

    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "NO_BRIEF_CANDIDATES"


def test_generate_brief_excludes_hits_used_by_previous_brief(db, make_user, seed_search_hits) -> None:
    """已被既往简报引用过的命中不再重复推送。"""
    user = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=user, count=2, top_score=0.9)

    briefing.generate_brief(db, actor=user, min_score=0.5)

    with pytest.raises(ApiError) as excinfo:
        briefing.generate_brief(db, actor=user, min_score=0.5)
    assert excinfo.value.code == "NO_BRIEF_CANDIDATES"


def test_generate_brief_sets_broadcast_only_for_admin_shared_group(db, make_user, seed_search_hits) -> None:
    """仅管理员基于共享关键词组生成的简报才标记为群发。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    member = make_user(email="member@imut.edu.cn", username="member")

    shared = seed_search_hits(owner=admin, count=1, is_shared=True)[0]
    admin_brief = briefing.generate_brief(db, actor=admin, group=shared, min_score=0.5)
    assert admin_brief.is_broadcast is True

    private = seed_search_hits(owner=member, count=1, is_shared=False)[0]
    member_brief = briefing.generate_brief(db, actor=member, group=private, min_score=0.5)
    assert member_brief.is_broadcast is False


def test_generate_brief_ignores_other_users_groups(db, make_user, seed_search_hits) -> None:
    """他人私有关键词组的命中不会进入我的简报。"""
    owner = make_user(email="owner@imut.edu.cn")
    other = make_user(email="other@imut.edu.cn", username="other")
    seed_search_hits(owner=owner, count=2)

    with pytest.raises(ApiError) as excinfo:
        briefing.generate_brief(db, actor=other, min_score=0.5)

    assert excinfo.value.code == "NO_BRIEF_CANDIDATES"


# --------------------------------------------------------------------------------------
# 审核（FR1.5）
# --------------------------------------------------------------------------------------


def test_submit_and_approve_flow(db, make_user, seed_search_hits) -> None:
    """draft → pending_review → approved，全程留痕。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)

    briefing.submit_for_review(db, brief=brief, actor=admin)
    assert brief.status == BriefStatus.pending_review.value

    briefing.approve_brief(db, brief=brief, actor=admin, reason="内容合规")
    assert brief.status == BriefStatus.approved.value
    assert brief.reviewed_by == admin.id
    assert brief.reviewed_at is not None
    assert brief.review_reason == "内容合规"
    assert brief.scheduled_send_at is not None

    actions = _actions(db)
    assert "brief.submit_review" in actions
    assert "brief.approve" in actions


def test_approve_requires_admin(db, make_user, seed_search_hits) -> None:
    """非管理员不能审核。"""
    member = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=member, count=1)
    brief = briefing.generate_brief(db, actor=member, min_score=0.5)
    briefing.submit_for_review(db, brief=brief, actor=member)

    with pytest.raises(ApiError) as excinfo:
        briefing.approve_brief(db, brief=brief, actor=member)

    assert excinfo.value.status_code == 403


def test_approve_requires_pending_status(db, make_user, seed_search_hits) -> None:
    """未提交审核的草稿不能直接通过。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)

    with pytest.raises(ApiError) as excinfo:
        briefing.approve_brief(db, brief=brief, actor=admin)

    assert excinfo.value.status_code == 409


def test_reject_requires_reason_and_allows_resubmit(db, make_user, seed_search_hits) -> None:
    """驳回必须填原因；驳回后可修改并重新提交。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    briefing.submit_for_review(db, brief=brief, actor=admin)

    with pytest.raises(ApiError) as excinfo:
        briefing.reject_brief(db, brief=brief, actor=admin, reason="   ")
    assert excinfo.value.code == "REASON_REQUIRED"

    briefing.reject_brief(db, brief=brief, actor=admin, reason="来源不可靠")
    assert brief.status == BriefStatus.rejected.value
    assert brief.review_reason == "来源不可靠"

    briefing.submit_for_review(db, brief=brief, actor=admin)
    assert brief.status == BriefStatus.pending_review.value
    assert brief.review_reason is None


def test_update_brief_removes_items_and_renumbers(db, make_user, seed_search_hits) -> None:
    """修改简报：移除条目后重新编号并更新统计。"""
    user = make_user(email="member@imut.edu.cn")
    _group, _run, hits = seed_search_hits(owner=user, count=3)
    brief = briefing.generate_brief(db, actor=user, min_score=0.5)
    items = db.scalars(
        select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
    ).all()

    briefing.update_brief(
        db, brief=brief, actor=user, title="手工修订标题", remove_item_ids=[items[0].id]
    )

    assert brief.title == "手工修订标题"
    assert brief.items_count == 2
    remaining = db.scalars(
        select(BriefItem).where(BriefItem.brief_id == brief.id).order_by(BriefItem.rank)
    ).all()
    assert [item.rank for item in remaining] == [1, 2]
    assert hits[1].id == remaining[0].hit_id


def test_update_brief_forbidden_after_approval(db, make_user, seed_search_hits) -> None:
    """审核通过后禁止改内容，避免「审核通过后再改」。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    briefing.submit_for_review(db, brief=brief, actor=admin)
    briefing.approve_brief(db, brief=brief, actor=admin)

    with pytest.raises(ApiError) as excinfo:
        briefing.update_brief(db, brief=brief, actor=admin, title="偷偷改标题")

    assert excinfo.value.status_code == 409


# --------------------------------------------------------------------------------------
# 发送（FR1.4 通道与成功率）
# --------------------------------------------------------------------------------------


def _approve(db, admin, brief):
    briefing.submit_for_review(db, brief=brief, actor=admin)
    return briefing.approve_brief(db, brief=brief, actor=admin)


def test_send_requires_approval(db, make_user, seed_search_hits) -> None:
    """未通过审核一律不能发送（禁止绕过审核）。"""
    user = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=user, count=1)
    brief = briefing.generate_brief(db, actor=user, min_score=0.5)
    briefing.submit_for_review(db, brief=brief, actor=user)

    with pytest.raises(ApiError) as excinfo:
        briefing.send_brief(db, brief=brief, actor=user)

    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "BRIEF_NOT_APPROVED"


def test_send_inbox_success_and_email_skipped_when_unconfigured(db, make_user, seed_search_hits) -> None:
    """未配置 SMTP 时：站内记为成功，邮件记为 skipped 且带原因（不伪装成功）。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=2)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    _approve(db, admin, brief)

    brief, records = briefing.send_brief(db, brief=brief, actor=admin)

    assert brief.status == BriefStatus.sent.value
    assert brief.sent_at is not None
    channels = {record.channel: record.status for record in records}
    assert channels["inbox"] == "success"
    assert channels["email"] == "skipped"
    email_record = next(record for record in records if record.channel == "email")
    assert email_record.error is not None and "SMTP" in email_record.error
    assert "brief.send" in _actions(db)


def test_send_email_success_and_failure_are_recorded(
    db, make_user, seed_search_hits, monkeypatch
) -> None:
    """配置了邮件通道时：成功与失败都要逐条记录（失败不影响站内）。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    _approve(db, admin, brief)
    monkeypatch.setattr(Settings, "email_channel_ready", property(lambda self: True))

    def failing_sender(to_email: str, subject: str, body: str) -> None:
        raise RuntimeError("SMTP 连接被拒绝")

    brief, records = briefing.send_brief(db, brief=brief, actor=admin, email_sender=failing_sender)

    email_record = next(record for record in records if record.channel == "email")
    assert email_record.status == "failed"
    assert "SMTP 连接被拒绝" in (email_record.error or "")

    # 站内投递仍成功
    assert any(record.channel == "inbox" and record.status == "success" for record in records)

    stats = delivery.delivery_stats(db)
    assert stats["success"] == 1
    assert stats["failed"] == 1
    assert stats["success_rate"] == 0.5


def test_delivery_stats_excludes_skipped(db, make_user, seed_search_hits) -> None:
    """统计口径：skipped（通道未配置）不计入成功率分母。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    _approve(db, admin, brief)
    briefing.send_brief(db, brief=brief, actor=admin)

    stats = delivery.delivery_stats(db)

    assert stats["skipped"] == 1
    assert stats["attempted"] == 1
    assert stats["success_rate"] == 1.0
    assert "不计入成功率分母" in str(stats["note"])


def test_broadcast_brief_includes_all_approved_members(db, make_user, seed_search_hits) -> None:
    """群发简报的收件人包含全部已审核会员，未审核账号被排除。"""
    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    make_user(email="member@imut.edu.cn", username="member")
    make_user(email="pending@imut.edu.cn", username="pending", status=UserStatus.pending)
    shared = seed_search_hits(owner=admin, count=1, is_shared=True)[0]
    brief = briefing.generate_brief(db, actor=admin, group=shared, min_score=0.5)

    recipients = briefing.recipients_for(db, brief)

    emails = sorted(user.email for user in recipients)
    assert emails == ["admin@imut.edu.cn", "member@imut.edu.cn"]


# --------------------------------------------------------------------------------------
# 定时任务（FR1.1 / FR1.5）
# --------------------------------------------------------------------------------------


def test_find_due_groups_respects_schedule_and_last_run(db, make_user, seed_search_hits) -> None:
    """到期判定：manual 永不自动执行；daily 在超过 24 小时后到期。"""
    user = make_user(email="member@imut.edu.cn")
    manual = seed_search_hits(owner=user, count=1, schedule="manual")[0]
    daily = seed_search_hits(owner=user, count=1, schedule="daily")[0]
    daily.last_run_at = utcnow()
    disabled = seed_search_hits(owner=user, count=1, schedule="weekly", enabled=False)[0]
    db.commit()

    due = scheduler.find_due_groups(db)

    assert daily not in due  # 刚跑过
    assert manual not in due  # 手动组不参与定时
    assert disabled not in due  # 已停用

    from datetime import timedelta

    daily.last_run_at = utcnow() - timedelta(days=2)
    db.commit()
    assert daily in scheduler.find_due_groups(db)


def test_find_due_groups_skips_groups_of_disabled_owner(db, make_user, seed_search_hits) -> None:
    """创建者被停用后不再代其执行检索。"""
    user = make_user(email="member@imut.edu.cn", status=UserStatus.disabled)
    seed_search_hits(owner=user, count=1, schedule="daily")

    assert scheduler.find_due_groups(db) == []


def test_run_due_searches_executes_and_audits(db, make_user, seed_search_hits, monkeypatch) -> None:
    """定时检索：对到期组执行检索并记录 scheduled_search 审计。"""
    user = make_user(email="member@imut.edu.cn")
    group = seed_search_hits(owner=user, count=1, schedule="daily")[0]
    calls: list[str] = []

    def fake_run_group(_db, *, group, actor, sources=None, **_kwargs):  # noqa: ANN001, ANN202
        calls.append(str(group.id))
        group.last_run_at = utcnow()
        _db.commit()
        return []

    monkeypatch.setattr("app.services.scheduler.runner.run_group", fake_run_group)

    summary = scheduler.run_due_searches(db)

    assert summary["due_groups"] == 1
    assert summary["executed_groups"] == 1
    assert calls == [str(group.id)]
    assert "search.scheduled_run" in _actions(db)


def test_run_due_searches_isolates_group_failures(db, make_user, seed_search_hits, monkeypatch) -> None:
    """单个组执行失败不阻断其它组，且失败原因留痕。"""
    user = make_user(email="member@imut.edu.cn")
    seed_search_hits(owner=user, count=1, schedule="daily")
    seed_search_hits(owner=user, count=1, schedule="weekly")

    def failing_run_group(*_args, **_kwargs):
        raise RuntimeError("上游限流")

    monkeypatch.setattr("app.services.scheduler.runner.run_group", failing_run_group)

    summary = scheduler.run_due_searches(db)

    assert summary["due_groups"] == 2
    assert summary["executed_groups"] == 0
    db.expire_all()
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "search.scheduled_run")).all()
    assert len(audits) == 2
    assert all(item.detail and item.detail.get("result") == "failed" for item in audits)
    assert all(item.reason and "上游限流" in item.reason for item in audits)


def test_dispatch_due_briefs_only_sends_approved_and_due(db, make_user, seed_search_hits) -> None:
    """定时发送只处理「已审核通过且已到时间」的简报。"""
    from datetime import timedelta

    admin = make_user(email="admin@imut.edu.cn", role=UserRole.admin)
    seed_search_hits(owner=admin, count=1)
    brief = briefing.generate_brief(db, actor=admin, min_score=0.5)
    _approve(db, admin, brief)

    # 已审核但尚未到时间 → 不发送
    brief.scheduled_send_at = utcnow() + timedelta(hours=1)
    db.commit()
    assert scheduler.dispatch_due_briefs(db)["sent_briefs"] == 0

    # 未通过审核（草稿）即使已到时间也不会被发送
    draft = Brief(
        title="故意造一张到期草稿",
        period=BriefPeriod.daily.value,
        status=BriefStatus.draft.value,
        owner_id=admin.id,
        scheduled_send_at=utcnow() - timedelta(hours=1),
    )
    db.add(draft)
    db.commit()
    assert scheduler.dispatch_due_briefs(db)["due_briefs"] == 0
    db.refresh(draft)
    assert draft.status == BriefStatus.draft.value

    # 到达时间后应被发送
    brief.scheduled_send_at = utcnow() - timedelta(seconds=10)
    db.commit()
    summary = scheduler.dispatch_due_briefs(db)

    assert summary["due_briefs"] == 1
    assert summary["sent_briefs"] == 1
    db.refresh(brief)
    assert brief.status == BriefStatus.sent.value


def test_celery_beat_schedule_registers_periodic_tasks() -> None:
    """Celery Beat 必须注册定时检索与简报发送两个周期任务（R24 的配置证据）。"""
    from app.tasks.celery_app import celery_app

    schedule = celery_app.conf.beat_schedule
    assert "scan-scheduled-searches" in schedule
    assert "dispatch-due-briefs" in schedule
    assert (
        schedule["scan-scheduled-searches"]["task"] == "app.tasks.jobs.run_scheduled_searches"
    )
    assert schedule["dispatch-due-briefs"]["task"] == "app.tasks.jobs.dispatch_due_briefs"
