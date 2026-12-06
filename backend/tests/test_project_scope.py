"""课题维度过滤（B2-10）。

## 测什么

5 个 list 接口都要支持同一套三态语义（全部 / 某课题 / 未分类）。这里不逐页重复
「切课题后列表变了」的端到端流程 —— 那是 B2-11 的活儿，需要前端。

本文件钉的是**后端契约**，共三类：

1. **三态语义**：不传 = 全部、传 id = 该课题、`uncategorized=true` = 只有 NULL。
2. **total 与 items 同步**：分页总数必须跟着过滤。只过滤 items 不过滤 total 是本
   仓库出现过的「共 9 条却只列出 3 条、分页器多出空页」缺陷。
3. **互斥校验**：`project_id` 与 `uncategorized` 同时给 → 400，不猜。

## 为什么用接口层测，而不是只测 `apply_project_filter`

`project_scope.py` 里那个纯函数当然要测（最后一段）。但**真正的风险在接线**：
5 个接口各把参数传进各自的 service，任何一处漏传、传错、把 total 忘了加条件，
纯函数测试都发现不了。所以主力用例全走 HTTP。
"""

import uuid

import pytest

from app.models.experiment import ExperimentRecord, ExperimentRecordStatus
from app.models.paper import PaperDraft, PaperStatus
from app.models.review import Review, ReviewStatus
from app.models.submission import SubmissionRecord, SubmissionStatus
from app.services import project_scope

PROJECTS = "/api/v1/library/projects"
REVIEWS = "/api/v1/reviews"
PAPERS = "/api/v1/papers"
#: **注意路径**：实验记录的接口挂在 `/experiment-records`（`experiments.py` 的 prefix），
#: 而 `/api/v1/experiments` 是 `feedback.py` 里的 **A/B 实验**（闭环反馈 FR4）——
#: 两者名字像、含义完全不同。第一版这里写成 `/api/v1/experiments`，
#: 于是 test_experiments_project_filter 测的是别人的接口、全红。
EXPERIMENTS = "/api/v1/experiment-records"
ACHIEVEMENTS = "/api/v1/achievements"
SUBMISSIONS = "/api/v1/submissions"


def _project(client, headers, name: str) -> str:
    resp = client.post(PROJECTS, headers=headers, json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _review(db, user, *, topic: str, project_id=None) -> Review:
    row = Review(
        title=f"文献综述：{topic}",
        topic=topic,
        status=ReviewStatus.completed.value,
        owner_id=user.id,
        doc_ids=[],
        project_id=project_id,
    )
    db.add(row)
    db.commit()
    return row


def _paper(db, user, *, title: str, project_id=None) -> PaperDraft:
    row = PaperDraft(
        title=title,
        owner_id=user.id,
        status=PaperStatus.drafting.value,
        project_id=project_id,
    )
    db.add(row)
    db.commit()
    return row


def _experiment(db, user, *, title: str, project_id=None) -> ExperimentRecord:
    row = ExperimentRecord(
        title=title,
        owner_id=user.id,
        status=ExperimentRecordStatus.finished.value,
        project_id=project_id,
    )
    db.add(row)
    db.commit()
    return row


def _submission(db, user, *, paper_title: str, project_id=None) -> SubmissionRecord:
    row = SubmissionRecord(
        paper_title=paper_title,
        venue="Additive Manufacturing",
        owner_id=user.id,
        status=SubmissionStatus.submitted.value,
        project_id=project_id,
    )
    db.add(row)
    db.commit()
    return row


# ---------------------------------------------------------------------------
# 纯函数：三态与互斥
# ---------------------------------------------------------------------------


def test_resolve_scope_three_states() -> None:
    """不传 → (None, False) 即「不过滤」；传 id → 该 id；uncategorized → 只未分类。"""
    assert project_scope.resolve_project_scope(project_id=None, uncategorized=False) == (
        None,
        False,
    )
    pid = uuid.uuid4()
    assert project_scope.resolve_project_scope(project_id=pid, uncategorized=False) == (
        pid,
        False,
    )
    assert project_scope.resolve_project_scope(project_id=None, uncategorized=True) == (
        None,
        True,
    )


def test_resolve_scope_rejects_conflict() -> None:
    """同时指定课题与未分类 = 语义矛盾，直接 400，不猜哪个优先。"""
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as exc:
        project_scope.resolve_project_scope(
            project_id=uuid.uuid4(), uncategorized=True
        )
    assert exc.value.status_code == 400
    assert exc.value.code == "PROJECT_FILTER_CONFLICT"


# ---------------------------------------------------------------------------
# 综述列表
# ---------------------------------------------------------------------------


def test_reviews_project_filter_three_states(client, db, make_user, bearer) -> None:
    """综述：不传看全部、传 id 看该课题、uncategorized 只看未分类。"""
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    _review(db, user, topic="课题内的", project_id=uuid.UUID(pid))
    _review(db, user, topic="未分类的")

    headers = bearer(user)

    # 不传：全部 2 条（**这是与计划表原文的关键差异**：不传是全部不是未分类）
    all_body = client.get(REVIEWS, headers=headers).json()
    assert all_body["total"] == 2

    only_p = client.get(REVIEWS, headers=headers, params={"project_id": pid}).json()
    assert only_p["total"] == 1
    assert only_p["items"][0]["topic"] == "课题内的"

    only_u = client.get(REVIEWS, headers=headers, params={"uncategorized": True}).json()
    assert only_u["total"] == 1
    assert only_u["items"][0]["topic"] == "未分类的"


def test_reviews_total_follows_filter(client, db, make_user, bearer) -> None:
    """total 必须跟着过滤 —— 否则分页器按 total 算页数会多出空页。

    造 5 条，其中 1 条归课题；过滤后 total 必须是 1，而不是 5。
    """
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    _review(db, user, topic="课题内的", project_id=uuid.UUID(pid))
    for i in range(4):
        _review(db, user, topic=f"未分类 {i}")

    body = client.get(REVIEWS, headers=user and bearer(user), params={"project_id": pid}).json()
    assert body["total"] == 1
    assert len(body["items"]) == 1


# ---------------------------------------------------------------------------
# 论文列表
# ---------------------------------------------------------------------------


def test_papers_project_filter(client, db, make_user, bearer) -> None:
    """论文草稿：三态 + total 同步。"""
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    _paper(db, user, title="课题内的论文", project_id=uuid.UUID(pid))
    _paper(db, user, title="未分类的论文")
    headers = bearer(user)

    assert client.get(PAPERS, headers=headers).json()["total"] == 2
    in_p = client.get(PAPERS, headers=headers, params={"project_id": pid}).json()
    assert in_p["total"] == 1
    assert in_p["items"][0]["title"] == "课题内的论文"
    un = client.get(PAPERS, headers=headers, params={"uncategorized": True}).json()
    assert un["total"] == 1
    assert un["items"][0]["title"] == "未分类的论文"


# ---------------------------------------------------------------------------
# 实验列表
# ---------------------------------------------------------------------------


def test_experiments_project_filter(client, db, make_user, bearer) -> None:
    """实验记录：三态 + total 同步。"""
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    _experiment(db, user, title="课题内的实验", project_id=uuid.UUID(pid))
    _experiment(db, user, title="未分类的实验")
    headers = bearer(user)

    assert client.get(EXPERIMENTS, headers=headers).json()["total"] == 2
    in_p = client.get(EXPERIMENTS, headers=headers, params={"project_id": pid}).json()
    assert in_p["total"] == 1
    assert in_p["items"][0]["title"] == "课题内的实验"
    un = client.get(EXPERIMENTS, headers=headers, params={"uncategorized": True}).json()
    assert un["total"] == 1


# ---------------------------------------------------------------------------
# 投稿列表
# ---------------------------------------------------------------------------


def test_submissions_project_filter(client, db, make_user, bearer) -> None:
    """投稿记录：三态 + total 同步。"""
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    _submission(db, user, paper_title="课题内的投稿", project_id=uuid.UUID(pid))
    _submission(db, user, paper_title="未分类的投稿")
    headers = bearer(user)

    assert client.get(SUBMISSIONS, headers=headers).json()["total"] == 2
    in_p = client.get(SUBMISSIONS, headers=headers, params={"project_id": pid}).json()
    assert in_p["total"] == 1
    assert in_p["items"][0]["paper_title"] == "课题内的投稿"
    un = client.get(SUBMISSIONS, headers=headers, params={"uncategorized": True}).json()
    assert un["total"] == 1


# ---------------------------------------------------------------------------
# 成果列表（不分页，只验过滤）
# ---------------------------------------------------------------------------


def test_achievements_project_filter(client, db, make_user, bearer) -> None:
    """成果：三态。这个接口返回数组、没有 total，只断条数。"""
    user = make_user()
    pid = _project(client, bearer(user), "材料 · 增材制造")
    headers = bearer(user)

    # 用接口建成果（它有必填字段，直接造 ORM 容易漏）
    for title, project in [("课题内成果", pid), ("未分类成果", None)]:
        payload = {
            "kind": "paper",
            "title": title,
            "include_in_ppt": True,
        }
        if project:
            payload["project_id"] = project
        resp = client.post(ACHIEVEMENTS, headers=headers, json=payload)
        assert resp.status_code == 201, resp.text

    assert len(client.get(ACHIEVEMENTS, headers=headers).json()) == 2
    in_p = client.get(ACHIEVEMENTS, headers=headers, params={"project_id": pid}).json()
    assert len(in_p) == 1
    assert in_p[0]["title"] == "课题内成果"
    un = client.get(ACHIEVEMENTS, headers=headers, params={"uncategorized": True}).json()
    assert len(un) == 1
    assert un[0]["title"] == "未分类成果"


# ---------------------------------------------------------------------------
# 互斥：5 个接口一致
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", [REVIEWS, PAPERS, EXPERIMENTS, ACHIEVEMENTS, SUBMISSIONS]
)
def test_conflict_returns_400_on_all_lists(client, make_user, bearer, path) -> None:
    """5 个接口对「同时给 project_id 与 uncategorized」都得报 400。

    参数化是为了防「某个接口忘了调 resolve_project_scope」——
    漏了那个接口会静默忽略其中一个参数，用户看到的是「筛选没生效」。
    """
    user = make_user()
    resp = client.get(
        path,
        headers=bearer(user),
        params={"project_id": str(uuid.uuid4()), "uncategorized": True},
    )
    assert resp.status_code == 400, f"{path} 应报 400，实际 {resp.status_code}"
    assert resp.json()["code"] == "PROJECT_FILTER_CONFLICT"
