"""章节版本历史（B4-8）的测试。

守六件事，每件对应一个「不做会静默出错」的场景：

1. **改三次有历史**：连续保存三次，版本表里能看到被覆盖的那两版；
2. **快照存的是覆盖前**：存下来的内容必须是「上一版」，不是「刚存的这版」；
   写反了用户点回滚会回到刚刚那一版，看起来像「回滚没生效」；
3. **空保存不产生历史**：内容没变的重复保存不该刷满时间轴（前端会重复保存）；
4. **回滚**：内容与标题一起回滚，`revision` 往前走（不能改回旧值）；
5. **回滚本身留痕**：回滚前先存一版当前内容，否则手滑点错就永久丢了当前稿；
6. **边界**：版本归属校验（拿别章的版本 id 回滚必须 404）、
   参考文献章不可回滚、超过 20 版剪枝。
"""

from __future__ import annotations

import uuid

import pytest

from app.models.paper_version import PaperSectionVersion
from app.services import paper_version

PAPERS = "/api/v1/papers"


def _draft_with_section(client, user, bearer) -> tuple[str, str]:
    """建一篇草稿，返回 (draft_id, 引言章 id)。"""
    data = client.post(f"{PAPERS}", json={"title": "版本测试"}, headers=bearer(user)).json()
    return data["id"], data["sections"][1]["id"]


def _save(client, user, bearer, sid: str, content: str, title: str | None = None) -> dict:
    payload: dict = {"content": content}
    if title is not None:
        payload["title"] = title
    resp = client.put(f"{PAPERS}/sections/{sid}", json=payload, headers=bearer(user))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _versions(client, user, bearer, sid: str) -> list[dict]:
    resp = client.get(f"{PAPERS}/sections/{sid}/versions", headers=bearer(user))
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


class TestSnapshotOnSave:
    """保存时留历史。"""

    def test_first_save_creates_one_version(self, client, make_user, bearer):
        """首次保存（从空到有内容）也会留一版空白 —— 那是「原来的样子」。

        有人会觉得「空内容不值得存」。但用户如果保存了三次、第三次才写好，
        他想退回「还没写」的状态时，那一版必须存在。
        """
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "第一版")
        items = _versions(client, user, bearer, sid)
        assert len(items) == 1
        # 存的是覆盖前的样子（空）
        assert items[0]["content"] == ""
        assert items[0]["reason"] == "save"

    def test_three_saves_leave_two_versions(self, client, make_user, bearer):
        """改三次 → 历史里有两版（第三次的「前」是第二版）。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "第一版")
        _save(client, user, bearer, sid, "第二版")
        _save(client, user, bearer, sid, "第三版")

        items = _versions(client, user, bearer, sid)
        # 新→旧：第二版、第一版、（首次保存前的空白版）
        assert [item["content"] for item in items] == ["第二版", "第一版", ""]

    def test_snapshot_is_content_before_overwrite(self, client, make_user, bearer):
        """**快照存的是覆盖前**，不是覆盖后。

        这条是整套东西最容易写反的地方：先覆盖再拍快照，存下来的是「刚存的那版」，
        用户点回滚会回到原处，看起来像「回滚没生效」。
        """
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "原来那版")
        _save(client, user, bearer, sid, "后来那版")

        items = _versions(client, user, bearer, sid)
        assert items[0]["content"] == "原来那版", "最新一条历史必须是「上一版」"
        assert "后来那版" not in [item["content"] for item in items]

    def test_same_content_save_does_not_grow_history(self, client, make_user, bearer):
        """内容没变的重复保存不产生历史。

        前端会重复保存（Ctrl+S 连按、保存后失焦再触发 change）。每次都记一版
        会让时间轴被十几条相同的「第三版」刷满，把真正想留的那版挤出 20 条窗口。
        但 `revision` 仍然 +1 —— 那是乐观锁，不能因为内容没变就不动。
        """
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        first = _save(client, user, bearer, sid, "同样的内容")
        items_after_first = _versions(client, user, bearer, sid)
        second = _save(client, user, bearer, sid, "同样的内容")
        items_after_second = _versions(client, user, bearer, sid)

        assert len(items_after_second) == len(items_after_first), "相同内容不该新增历史"
        assert second["revision"] == first["revision"] + 1, "revision 是乐观锁，照常 +1"

    def test_title_change_also_snapshots(self, client, make_user, bearer):
        """只改标题也要留一版（标题也在历史里）。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "正文", title="1. 引言")
        before = _versions(client, user, bearer, sid)
        _save(client, user, bearer, sid, "正文", title="1. 研究背景")

        items = _versions(client, user, bearer, sid)
        assert len(items) == len(before) + 1
        assert items[0]["title"] == "1. 引言", "历史里要能看到改之前的标题"


class TestRestore:
    """回滚。"""

    def test_restore_brings_back_content_and_title(self, client, make_user, bearer):
        """**内容与标题一起回滚**。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "旧正文", title="旧标题")
        _save(client, user, bearer, sid, "新正文", title="新标题")

        target = _versions(client, user, bearer, sid)[0]
        assert target["content"] == "旧正文"

        resp = client.post(
            f"{PAPERS}/sections/{sid}/versions/{target['id']}/restore",
            headers=bearer(user),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["content"] == "旧正文"
        assert body["title"] == "旧标题"

    def test_restore_advances_revision(self, client, make_user, bearer):
        """回滚时 `revision` 必须**往前走**，不能改回旧值。

        改回旧值会让别的标签页手里的 `expected_revision` 突然「又对了」，
        于是它拿着过期内容能覆盖成功 —— 这正是乐观锁要防的事。
        """
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "旧正文")
        latest = _save(client, user, bearer, sid, "新正文")
        before_restore = latest["revision"]

        target = _versions(client, user, bearer, sid)[0]
        resp = client.post(
            f"{PAPERS}/sections/{sid}/versions/{target['id']}/restore",
            headers=bearer(user),
        )
        assert resp.json()["revision"] == before_restore + 1

    def test_restore_itself_is_snapshotted(self, client, make_user, bearer):
        """回滚前先给当前存一版 —— 手滑点错也能退回来。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "旧正文")
        _save(client, user, bearer, sid, "当前正文")

        target = _versions(client, user, bearer, sid)[0]
        client.post(
            f"{PAPERS}/sections/{sid}/versions/{target['id']}/restore",
            headers=bearer(user),
        )

        items = _versions(client, user, bearer, sid)
        assert items[0]["reason"] == "restore"
        assert items[0]["content"] == "当前正文", "回滚前的当前内容必须留在历史里"

    def test_restore_then_restore_again_returns(self, client, make_user, bearer):
        """回滚之后还能再回滚回来（这条链路要能来回走）。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        _save(client, user, bearer, sid, "A")
        _save(client, user, bearer, sid, "B")

        # 回滚到 A
        first = next(item for item in _versions(client, user, bearer, sid) if item["content"] == "A")
        client.post(f"{PAPERS}/sections/{sid}/versions/{first['id']}/restore", headers=bearer(user))

        # 再回滚到 B（此时 B 是「restore 那条快照」的内容）
        back = next(item for item in _versions(client, user, bearer, sid) if item["content"] == "B")
        resp = client.post(
            f"{PAPERS}/sections/{sid}/versions/{back['id']}/restore", headers=bearer(user)
        )
        assert resp.json()["content"] == "B"


class TestBoundaries:
    """边界与权限。"""

    def test_version_belongs_to_section(self, client, make_user, bearer):
        """拿别章的版本 id 回滚必须 404，不能「回滚成功但回错了章」。"""
        user = make_user()
        draft_id, sid = _draft_with_section(client, user, bearer)
        _save(client, user, bearer, sid, "甲章内容")
        other_sid = client.get(f"{PAPERS}/{draft_id}", headers=bearer(user)).json()["sections"][2]["id"]
        _save(client, user, bearer, other_sid, "乙章内容")

        foreign = _versions(client, user, bearer, other_sid)[0]
        resp = client.post(
            f"{PAPERS}/sections/{sid}/versions/{foreign['id']}/restore",
            headers=bearer(user),
        )
        assert resp.status_code == 404
        assert resp.json()["code"] == "VERSION_NOT_FOUND"

    def test_other_user_cannot_read_versions(self, client, make_user, bearer):
        """别人的章节版本列表 404（不暴露存在性，与草稿同一口径）。"""
        owner = make_user(email="ver-a@imut.edu.cn")
        other = make_user(email="ver-b@imut.edu.cn")
        _, sid = _draft_with_section(client, owner, bearer)
        _save(client, owner, bearer, sid, "内容")

        resp = client.get(f"{PAPERS}/sections/{sid}/versions", headers=bearer(other))
        assert resp.status_code == 404

    def test_references_section_cannot_restore(self, client, db, make_user, bearer):
        """参考文献章由引用池生成，**即使版本存在也不许回滚**。

        ## 为什么这条要绕过接口直接调 service

        接口层先查版本（`get_owned_version`），而正常路径永远不给参考文献章
        拍快照 —— 所以走 HTTP 只能撞 404「版本不存在」，测不到「只读拦截」。
        那条拦截在 `paper_version.restore` 里，必须直接调它。
        """
        from app.models.paper import PaperSection

        user = make_user()
        draft_id, _ = _draft_with_section(client, user, bearer)
        sections = client.get(f"{PAPERS}/{draft_id}", headers=bearer(user)).json()["sections"]
        ref_brief = next(item for item in sections if item["section_kind"] == "references")
        ref = db.get(PaperSection, uuid.UUID(ref_brief["id"]))
        assert ref is not None

        fake = PaperSectionVersion(
            section_id=ref.id, title=ref.title, content="[1] 假文献", revision=1, reason="save"
        )
        db.add(fake)
        db.commit()

        with pytest.raises(Exception) as excinfo:
            paper_version.restore(db, ref, fake, editor=None)
        assert "参考文献" in str(excinfo.value)

    def test_prune_keeps_latest(self, client, db, make_user, bearer):
        """超过 `MAX_VERSIONS` 后只留最近的。"""
        user = make_user()
        _, sid = _draft_with_section(client, user, bearer)

        # 直接走 service 造 25 版（比 25 次 HTTP 快），再剪一次
        from app.models.paper import PaperSection

        section = db.get(PaperSection, uuid.UUID(sid))
        assert section is not None
        for index in range(25):
            section.content = f"第 {index} 版"
            db.add(
                PaperSectionVersion(
                    section_id=section.id,
                    title=section.title,
                    content=section.content,
                    revision=index + 1,
                    reason="save",
                )
            )
        db.commit()

        removed = paper_version.prune(db, section.id)
        db.commit()
        assert removed == 25 - paper_version.MAX_VERSIONS
        items = _versions(client, user, bearer, sid)
        assert len(items) == paper_version.MAX_VERSIONS


class TestReasonLabel:
    """快照原因的收敛。"""

    def test_unknown_reason_falls_back_to_save(self, client, db, make_user, bearer):
        """未知 reason 存库前收敛成 `save`。

        不收敛的话同一类动作会出现两种写法（`save` 与 `manual`），
        前端标签表要无限加分支，而统计「作者改了几次」也会漏。
        """
        assert paper_version._normalize_reason("manual") == "save"
        assert paper_version._normalize_reason(None) == "save"
        assert paper_version._normalize_reason("") == "save"

    def test_known_reason_preserved(self):
        for reason in paper_version.REASONS:
            assert paper_version._normalize_reason(reason) == reason
