"""审稿意见逐条（B5-34，2026-12-08）。

## 这个文件的重心

一半用例在测**解析器**：切错是这条任务最常见的失败，而「切错」不会报错 ——
它会安静地把 6 条意见变成 3 条（每条都变长），用户导入后才发现。

另一半在测**越权**：`/submissions/{submission_id}/comments/{comment_id}`
有两条路径参数，只校验 comment_id 的话，拿到别人的 id 就能改。

## 交付标准原文

「粘 6 条意见 → 6 行，各有状态」「粘 PDF 意见要能按编号切分，切错要能手改」。
"""
from __future__ import annotations

import uuid

import pytest

from app.services import submission_comments
from app.services.submission_comments import parse_comments


# ---------------------------------------------------------------------------
# 一、解析器：三种真实形态
# ---------------------------------------------------------------------------


def test_parse_chinese_numbering():
    """中文场景最常见的「1. 关于…」三连。"""
    text = """1. 关于实验设计，作者应补充对照组的说明。
2. 关于数据来源，请说明采集流程。
3. 建议增加与当前最优方法的对比。"""
    items = parse_comments(text)
    assert len(items) == 3
    assert items[0].no == 1
    assert "对照组" in items[0].comment
    assert items[2].original_no.startswith("3")


def test_parse_reviewer_sections_keeps_reviewer_number():
    """`Reviewer 1:` / `Reviewer 2:` 分段要保留审稿人编号。

    ## 为什么这条最关键

    不认分段的话，两轮审稿人的 6 条会混成一组连续编号 ——
    回复信里写「Reviewer 2 的第 1 条」就对不上了，而审稿人一眼看得出。
    """
    text = """Reviewer 1:
1. The paper lacks comparison with recent work.
2. However, the dataset is small.

Reviewer 2:
(1) Method is unclear.
(2) Please add ablation."""
    items = parse_comments(text)

    assert len(items) == 4
    assert [i.reviewer for i in items] == [1, 1, 2, 2]
    assert "comparison" in items[0].comment
    assert "Method is unclear" in items[2].comment


def test_parse_r_style_numbering():
    """`R1-1` / `R1-2` 这种「审稿人-编号」写法。"""
    text = """R1-1 The abstract should be shortened.
R1-2 Figure 3 is illegible."""
    items = parse_comments(text)

    assert len(items) == 2
    assert all(i.reviewer == 1 for i in items)
    assert items[0].original_no == "R1-1"


def test_parse_multiline_comment_is_one_item():
    """一条意见跨多行（含空行）仍算一条。

    审稿意见常是「一句话 + 空白 + 补充说明」两段。按段落切会把一条拆成两条，
    用户回复时就得写两份 —— 而审稿人只写了一件事。
    """
    text = """1. The experimental setup is not reproducible.

Specifically, the laser power is not given.
Please provide the full parameter list.

2. The discussion is thin."""
    items = parse_comments(text)

    assert len(items) == 2
    assert "Specifically" in items[0].comment
    assert "parameter list" in items[0].comment


def test_parse_without_numbering_falls_back_to_blank_lines():
    """完全没有编号时按空行分段（次优但可用）。

    用户从邮件里复制常丢掉编号。整段算一条等于没有逐条能力；
    每行算一条会把一句话拆散。空行分段是这两者的折中。
    """
    text = """实验设计部分需要补充对照组的说明。

数据来源没有交代清楚，请说明采集流程。"""
    items = parse_comments(text)

    assert len(items) == 2
    assert items[0].reviewer is None


def test_parse_empty_raises():
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as excinfo:
        parse_comments("   \n  \n ")
    assert excinfo.value.status_code == 400


def test_parse_orphan_number_is_dropped():
    """只有编号没有内容 → 丢掉（PDF 复制常在页顶留一个孤立的「1.」）。"""
    text = """1.
2. 这一条有真实内容。"""
    items = parse_comments(text)
    assert len(items) == 1
    assert "真实内容" in items[0].comment


def test_parse_numbering_restarts_do_not_collide():
    """两轮审稿人都从 1 编号时，`no` 用递增序号而不是原编号。

    直接用原编号会撞 `(submission_id, no)` 唯一约束 ——
    表现为「导入失败，500」，而用户看不出原因。
    """
    text = """Reviewer 1:
1. First round comment A.

Reviewer 2:
1. Second reviewer comment B."""
    items = parse_comments(text)
    assert [i.no for i in items] == [1, 2]
    # 原始编号仍是各自的「1.」
    assert all(i.original_no.startswith("1") for i in items)


# ---------------------------------------------------------------------------
# 二、入库（走接口）
# ---------------------------------------------------------------------------

BASE = "/api/v1/submissions"


def _make_submission(client, bearer, user, *, title="测试论文") -> str:
    resp = client.post(
        BASE,
        json={"paper_title": title, "venue": "测试期刊", "status": "submitted"},
        headers=bearer(user),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_import_six_comments_creates_six_rows(client, make_user, bearer):
    """交付标准：粘 6 条意见 → 6 行。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    text = "\n".join(f"{i}. 第 {i} 条意见内容" for i in range(1, 7))
    resp = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": text},
        headers=bearer(owner),
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["imported"] == 6
    assert len(body["comments"]) == 6
    assert body["summary"]["open"] == 6
    assert body["summary"]["total"] == 6


def test_parse_preview_does_not_write(client, make_user, bearer):
    """预览接口不写库 —— 用户可以反复调格式而不会留下脏数据。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    preview = client.post(
        f"{BASE}/{submission_id}/comments/parse",
        json={"text": "1. 第一条\n2. 第二条"},
        headers=bearer(owner),
    )
    assert preview.status_code == 200
    assert preview.json()["count"] == 2

    # 再查一次，库里应该还是空的
    listed = client.get(f"{BASE}/{submission_id}/comments", headers=bearer(owner))
    assert listed.json() == []


def test_append_continues_numbering(client, make_user, bearer):
    """第二次导入是**追加**，编号接在已有的后面。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 第一轮意见"},
        headers=bearer(owner),
    )
    resp = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 第二轮意见"},
        headers=bearer(owner),
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["imported"] == 1
    assert [c["no"] for c in body["comments"]] == [1, 2]


def test_replace_refuses_when_responses_exist(client, make_user, bearer):
    """`replace=true` 且已有回复 → 409，不清空。

    ## 为什么这条必须存在

    用户返修到一半（写了 4 条回复），想「重新导入一份更完整的意见列表」，
    一个 `replace` 就把他的回复全清了 —— 而且不可撤销。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    first = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 第一条意见"},
        headers=bearer(owner),
    ).json()
    comment_id = first["comments"][0]["id"]

    # 写一条回复
    client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"response": "已补充实验", "status": "addressed"},
        headers=bearer(owner),
    )

    resp = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 重来一遍", "replace": True},
        headers=bearer(owner),
    )

    assert resp.status_code == 409
    assert resp.json()["code"] == "COMMENTS_HAVE_RESPONSES"

    # 原数据还在
    listed = client.get(f"{BASE}/{submission_id}/comments", headers=bearer(owner))
    assert len(listed.json()) == 1
    assert listed.json()[0]["response"] == "已补充实验"


def test_replace_allowed_when_no_responses(client, make_user, bearer):
    """没有回复时 `replace` 可以清空重来。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 旧意见一\n2. 旧意见二"},
        headers=bearer(owner),
    )
    resp = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 新意见", "replace": True},
        headers=bearer(owner),
    )

    assert resp.status_code == 201
    body = resp.json()
    assert len(body["comments"]) == 1
    assert body["comments"][0]["comment"] == "新意见"


# ---------------------------------------------------------------------------
# 三、手改（切错能改）
# ---------------------------------------------------------------------------


def test_update_comment_text_and_status(client, make_user, bearer):
    """改正文与状态 —— 「切错要能手改」的直接实现。"""
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    created = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 切错的内容"},
        headers=bearer(owner),
    ).json()
    comment_id = created["comments"][0]["id"]

    resp = client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"comment": "改对之后的内容", "status": "declined"},
        headers=bearer(owner),
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["comment"] == "改对之后的内容"
    assert body["status"] == "declined"


def test_empty_response_string_clears_it(client, make_user, bearer):
    """传空字符串能把回复清空（`None` 才表示「不改」）。

    这两者的区别不写清的话，前端没法实现「撤销刚才写的回复」。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comment_id = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 意见"},
        headers=bearer(owner),
    ).json()["comments"][0]["id"]

    client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"response": "临时回复"},
        headers=bearer(owner),
    )
    # 只改 status，不传 response → response 保持不变
    kept = client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"status": "addressed"},
        headers=bearer(owner),
    )
    assert kept.json()["response"] == "临时回复"

    # 传空串 → 清空
    cleared = client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"response": ""},
        headers=bearer(owner),
    )
    assert cleared.json()["response"] is None


def test_invalid_status_rejected(client, make_user, bearer):
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    comment_id = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 意见"},
        headers=bearer(owner),
    ).json()["comments"][0]["id"]

    resp = client.patch(
        f"{BASE}/{submission_id}/comments/{comment_id}",
        json={"status": "unknown_status"},
        headers=bearer(owner),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "INVALID_STATUS"


def test_change_no_to_existing_value_is_conflict(client, make_user, bearer):
    """把编号改成已存在的值 → 409，并说明怎么绕过。

    直接让数据库抛 IntegrityError 会变成 500，用户看不出是「编号重复」。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    created = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 第一条\n2. 第二条"},
        headers=bearer(owner),
    ).json()
    second_id = created["comments"][1]["id"]

    resp = client.patch(
        f"{BASE}/{submission_id}/comments/{second_id}",
        json={"no": 1},
        headers=bearer(owner),
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "COMMENT_NO_TAKEN"


def test_delete_comment(client, make_user, bearer):
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    created = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 删掉这条\n2. 留下这条"},
        headers=bearer(owner),
    ).json()
    first_id = created["comments"][0]["id"]

    resp = client.delete(
        f"{BASE}/{submission_id}/comments/{first_id}", headers=bearer(owner)
    )
    assert resp.status_code == 204

    listed = client.get(f"{BASE}/{submission_id}/comments", headers=bearer(owner)).json()
    assert len(listed) == 1
    assert listed[0]["comment"] == "留下这条"


# ---------------------------------------------------------------------------
# 四、越权
# ---------------------------------------------------------------------------


def test_other_user_cannot_list_comments(client, make_user, bearer):
    owner = make_user(email="c-own@imut.edu.cn")
    other = make_user(email="c-other@imut.edu.cn")
    submission_id = _make_submission(client, bearer, owner)

    resp = client.get(f"{BASE}/{submission_id}/comments", headers=bearer(other))
    assert resp.status_code == 404


def test_other_user_cannot_patch_comment(client, make_user, bearer):
    """别人的 comment_id + 自己的 submission_id → 404。

    ## 为什么这条要专门测

    路由有两个路径参数（`submission_id` 与 `comment_id`）。若实现只按
    `comment_id` 查而不校验它属于哪个投稿，攻击者拿到别人的 comment_id
    就能改 —— 而 `submission_id` 填自己的，看起来完全合法。
    """
    owner = make_user(email="p-own@imut.edu.cn")
    other = make_user(email="p-other@imut.edu.cn")

    owner_sub = _make_submission(client, bearer, owner)
    other_sub = _make_submission(client, bearer, other, title="别人的论文")

    created = client.post(
        f"{BASE}/{owner_sub}/comments/import",
        json={"text": "1. 别人的意见"},
        headers=bearer(owner),
    ).json()
    owner_comment_id = created["comments"][0]["id"]

    # 用自己的投稿 id + 别人的意见 id
    resp = client.patch(
        f"{BASE}/{other_sub}/comments/{owner_comment_id}",
        json={"comment": "篡改"},
        headers=bearer(other),
    )
    assert resp.status_code == 404


def test_comment_no_uniqueness_is_per_submission(client, make_user, bearer):
    """不同投稿各自从 1 编号，不互相冲突。"""
    owner = make_user()
    sub_a = _make_submission(client, bearer, owner, title="论文A")
    sub_b = _make_submission(client, bearer, owner, title="论文B")

    for submission_id in (sub_a, sub_b):
        resp = client.post(
            f"{BASE}/{submission_id}/comments/import",
            json={"text": "1. 第一条"},
            headers=bearer(owner),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["comments"][0]["no"] == 1


def test_summary_counts_by_status(client, make_user, bearer):
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)
    created = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "1. 一\n2. 二\n3. 三"},
        headers=bearer(owner),
    ).json()

    ids = [c["id"] for c in created["comments"]]
    client.patch(f"{BASE}/{submission_id}/comments/{ids[0]}", json={"status": "addressed"}, headers=bearer(owner))
    client.patch(f"{BASE}/{submission_id}/comments/{ids[1]}", json={"status": "declined"}, headers=bearer(owner))

    reimported = client.post(
        f"{BASE}/{submission_id}/comments/import",
        json={"text": "4. 四"},
        headers=bearer(owner),
    ).json()

    assert reimported["summary"]["addressed"] == 1
    assert reimported["summary"]["declined"] == 1
    assert reimported["summary"]["open"] == 2
    assert reimported["summary"]["total"] == 4

def test_parse_preview_requires_login(client, make_user, bearer):
    """预览接口必须登录（2026-12-13 补的负向用例）。

    ## 为什么这条要存在

    它原来就是匿名的 —— 262 条路由里唯一一条非探针的匿名 POST。
    只做纯文本切分、不碰库，所以"看起来无所谓"，但它仍然消耗服务端 CPU，
    而且让「哪些接口需要登录」这个边界变糊。

    负向用例比正向更重要：正向用例（上面那条带 bearer 的）在**去掉鉴权之后
    照样通过**，只有这条会红 —— 这正是「加了鉴权但没人守」的典型形态。
    """
    owner = make_user()
    submission_id = _make_submission(client, bearer, owner)

    r = client.post(
        f"{BASE}/{submission_id}/comments/parse",
        json={"text": "1. 第一条"},
    )
    assert r.status_code == 401, (
        f"未登录也能调用预览接口（{r.status_code}）—— 鉴权又丢了"
    )

