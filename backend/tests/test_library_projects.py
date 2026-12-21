"""研究方向（文献库分区）的接口用例。

对应 2026-11-22 需求方要求「按研究方向分类」。覆盖四类：
1. CRUD 与重名守卫
2. 越权（别人的方向一律 404，不用 403 —— 403 会泄露存在性）
3. 过滤（UUID / none / 非法值）
4. 删除方向时文献退回未分类、批量归属

测试全部走接口，不直接动 ORM —— 这样权限判断、可见性过滤、事务提交都在覆盖范围内。
"""

import uuid

from app.models.user import UserRole

PROJECTS = "/api/v1/library/projects"
DOCS = "/api/v1/library/documents"
BATCH = f"{DOCS}/batch-project"


def _import(client, headers, *, title: str, project_id: str | None = None) -> dict:
    """用「手工录入」导入一篇文献，可选直接归到某个方向。"""
    payload: dict = {
        "source_type": "manual",
        "items": [{"title": title, "authors": ["张三"], "year": 2024}],
        "tags": ["测试"],
    }
    if project_id is not None:
        payload["project_id"] = project_id
    resp = client.post(f"{DOCS}/import", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _create_project(client, headers, name: str = "材料 · 增材制造", **extra) -> dict:
    resp = client.post(PROJECTS, headers=headers, json={"name": name, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


# ---------------- 1. CRUD ----------------


def test_list_projects_starts_empty_with_uncategorized(client, make_user, bearer):
    """没有方向时：items 为空，但未分类数要正确 —— 前端靠这个数字决定是否提示「建个方向」。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    _import(client, headers, title="残余应力来源分析")

    body = client.get(PROJECTS, headers=headers).json()
    assert body["items"] == []
    assert body["uncategorized"] == 1


def test_create_project_returns_own_fields(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)

    created = _create_project(
        client, headers, subject="material", description="激光增材缺陷", color="#16a34a"
    )
    assert created["name"] == "材料 · 增材制造"
    assert created["subject"] == "material"
    assert created["color"] == "#16a34a"
    assert created["document_count"] == 0
    assert created["is_archived"] is False


def test_create_project_rejects_duplicate_name(client, make_user, bearer):
    """同一人下重名 409：否则切换条上会出现两个一样的项，没法选。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    _create_project(client, headers)

    dup = client.post(PROJECTS, headers=headers, json={"name": "材料 · 增材制造"})
    assert dup.status_code == 409
    assert dup.json()["code"] == "PROJECT_NAME_TAKEN"


def test_create_project_rejects_blank_name(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    resp = client.post(PROJECTS, headers=headers, json={"name": "   "})
    assert resp.status_code == 422
    assert resp.json()["code"] == "PROJECT_NAME_EMPTY"


def test_update_project_renames_and_keeps_count(client, make_user, bearer):
    """改名改色不影响文献计数 —— 计数按 project_id 算，与名字无关。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    _import(client, headers, title="激光功率对孔隙率的影响", project_id=project["id"])

    patched = client.patch(
        f"{PROJECTS}/{project['id']}", headers=headers, json={"name": "材料 · 激光增材"}
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["name"] == "材料 · 激光增材"
    assert body["document_count"] == 1


def test_update_project_rejects_name_clash(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    first = _create_project(client, headers, name="方向甲")
    _create_project(client, headers, name="方向乙")

    clash = client.patch(f"{PROJECTS}/{first['id']}", headers=headers, json={"name": "方向乙"})
    assert clash.status_code == 409
    assert clash.json()["code"] == "PROJECT_NAME_TAKEN"


def test_archive_hides_from_active_but_keeps_data(client, make_user, bearer):
    """归档不是删除：仍然出现在列表里（is_archived=true），文献归属不变。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    _import(client, headers, title="归档用例文献", project_id=project["id"])

    archived = client.patch(
        f"{PROJECTS}/{project['id']}", headers=headers, json={"is_archived": True}
    ).json()
    assert archived["is_archived"] is True
    assert archived["document_count"] == 1


# ---------------- 2. 越权 ----------------


def test_other_users_project_is_404_not_403(client, make_user, bearer):
    """别人的方向对你「不存在」：403 会泄露「这个 id 确实存在」，404 不泄露。"""
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="other@imut.edu.cn")
    project = _create_project(client, bearer(owner))

    intruder = bearer(other)
    assert client.patch(
        f"{PROJECTS}/{project['id']}", headers=intruder, json={"name": "改名"}
    ).status_code == 404
    assert client.delete(f"{PROJECTS}/{project['id']}", headers=intruder).status_code == 404


def test_batch_assign_into_same_org_others_project_is_allowed(client, make_user, bearer):
    """同校别人建的方向可以当归宿（2026-12-21 终验改；原来是断言 404）。

    方向是读全量的团队资产（演示库 6 个方向都归 admin）→ 成员把自己的文献归进去
    不该报「研究方向不存在」。归属只改**自己的**文献的 project_id，不动方向本身。
    """
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="other@imut.edu.cn")
    project = _create_project(client, bearer(owner))

    other_headers = bearer(other)
    doc = _import(client, other_headers, title="我的文献")["created"][0]

    resp = client.post(
        BATCH,
        headers=other_headers,
        json={"document_ids": [doc["id"]], "project_id": project["id"]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 1
    # 方向还是 owner 的（没被改），改名仍限本人
    changed = client.patch(
        f"{PROJECTS}/{project['id']}", headers=other_headers, json={"name": "改名"}
    )
    assert changed.status_code == 404


def test_batch_assign_only_touches_own_documents(client, make_user, bearer):
    """批量归属只改自己的文献 —— 别人的（同校 team 可见的也算）一律 skipped。

    2026-12-21 终验修：原来按 `visible_condition(user)` 选文献，成员能把同校
    admin 的 team 文献改到自己方向里（实测抓到）。与 docstring「只改属于当前
    用户的文献」、与单篇修改的 can_modify 对齐后，这里应 updated=0 / skipped=1。
    """
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    intruder = make_user(role=UserRole.member, email="intruder@imut.edu.cn")
    owner_headers = bearer(owner)

    mine = _create_project(client, owner_headers)
    _import(client, owner_headers, title="owner 的 team 文献")
    doc_id = client.get(DOCS, headers=owner_headers).json()["items"][0]["id"]
    assert client.patch(
        f"{DOCS}/{doc_id}", headers=owner_headers, json={"visibility": "team"}
    ).status_code == 200

    # 别人的 team 文献：intruder 看得见，但不能改它的归属
    resp = client.post(
        BATCH,
        headers=bearer(intruder),
        json={"document_ids": [doc_id], "project_id": mine["id"]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 0
    assert resp.json()["skipped"] == 1


def test_batch_assign_into_other_org_project_is_404(client, make_user, make_org, bearer):
    """跨机构的方向不可见 → 归属仍是 404（不泄露存在性）。"""
    other_org = make_org(name="另一所大学")
    owner = make_user(role=UserRole.member, email="owner@other.edu.cn", org_id=other_org.id)
    outsider = make_user(role=UserRole.member, email="outsider@imut.edu.cn")
    project = _create_project(client, bearer(owner))

    doc = _import(client, bearer(outsider), title="外校的引用")["created"][0]
    resp = client.post(
        BATCH,
        headers=bearer(outsider),
        json={"document_ids": [doc["id"]], "project_id": project["id"]},
    )
    assert resp.status_code == 404


# ---------------- 3. 过滤 ----------------


def test_filter_by_project_id(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    _import(client, headers, title="归到方向的文献", project_id=project["id"])
    _import(client, headers, title="留在未分类的文献")

    inside = client.get(DOCS, headers=headers, params={"project_id": project["id"]}).json()
    assert inside["total"] == 1
    assert inside["items"][0]["title"] == "归到方向的文献"


def test_filter_uncategorized_with_none(client, make_user, bearer):
    """传 none 只看未分类 —— 前端「未分类」那一栏靠它。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    _import(client, headers, title="归到方向的文献", project_id=project["id"])
    _import(client, headers, title="留在未分类的文献")

    body = client.get(DOCS, headers=headers, params={"project_id": "none"}).json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "留在未分类的文献"


def test_filter_rejects_invalid_project_id(client, make_user, bearer):
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    resp = client.get(DOCS, headers=headers, params={"project_id": "not-a-uuid"})
    assert resp.status_code == 422
    assert resp.json()["code"] == "INVALID_PROJECT_ID"


# ---------------- 4. 归属变更 ----------------


def test_delete_project_returns_documents_to_uncategorized(client, make_user, bearer):
    """删方向不删文献：文献退回未分类，未分类数恢复。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    _import(client, headers, title="第一篇", project_id=project["id"])
    _import(client, headers, title="第二篇", project_id=project["id"])

    deleted = client.delete(f"{PROJECTS}/{project['id']}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["documents_uncategorized"] == 2

    body = client.get(PROJECTS, headers=headers).json()
    assert body["items"] == []
    assert body["uncategorized"] == 2


def test_batch_assign_and_reset(client, make_user, bearer):
    """批量归入后计数上升；传 project_id=null 再批量退回未分类。

    另外钉住 P3-⑱ 新增的 `previous`：**撤销靠它还原**。
    这里断言"改之前的归属"是 null（两篇刚导入、都未分类），
    否则前端撤销会把这些文献挪到错误的方向。
    """
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    first = _import(client, headers, title="批量甲")["created"][0]
    second = _import(client, headers, title="批量乙")["created"][0]

    moved = client.post(
        BATCH,
        headers=headers,
        json={"document_ids": [first["id"], second["id"]], "project_id": project["id"]},
    ).json()
    assert moved["updated"] == 2
    assert moved["skipped"] == 0
    # 改之前都未分类 —— 撤销时要能还原到这个状态
    assert {item["document_id"] for item in moved["previous"]} == {first["id"], second["id"]}
    assert all(item["project_id"] is None for item in moved["previous"])

    reset = client.post(
        BATCH,
        headers=headers,
        json={"document_ids": [first["id"]], "project_id": None},
    ).json()
    assert reset["updated"] == 1
    assert reset["skipped"] == 0
    # 退回未分类时，原归属是刚才那个方向
    assert reset["previous"] == [{"document_id": first["id"], "project_id": project["id"]}]

    body = client.get(PROJECTS, headers=headers).json()
    assert body["items"][0]["document_count"] == 1
    assert body["uncategorized"] == 1


def test_batch_skips_unknown_documents_without_failing(client, make_user, bearer):
    """一条无效 id 不该让整批失败 —— 批量操作里整体回滚会让用户反复试。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    doc = _import(client, headers, title="有效文献")["created"][0]

    result = client.post(
        BATCH,
        headers=headers,
        json={"document_ids": [doc["id"], str(uuid.uuid4())], "project_id": project["id"]},
    ).json()
    assert result["updated"] == 1
    assert result["skipped"] == 1
    # previous 只该含**真正被改到**的那条；无效 id 不该出现在撤销依据里，
    # 否则前端撤销会拿一个不存在的 id 去请求
    assert [item["document_id"] for item in result["previous"]] == [doc["id"]]


def test_import_with_project_id_assigns_immediately(client, make_user, bearer):
    """导入时就带归属：省掉「先导入再批量改」的第二步。"""
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)

    _import(client, headers, title="导入即归属", project_id=project["id"])

    body = client.get(PROJECTS, headers=headers).json()
    assert body["items"][0]["document_count"] == 1
    assert body["uncategorized"] == 0


# ---------------- 5. 可见性放宽（2026-11-22 功能测试修复） ----------------


def test_projects_are_visible_to_everyone_but_editable_by_owner_only(client, make_user, bearer):
    """方向读全量、写限本人。

    原实现按 `owner_id` 过滤列表，导致演示主账号 admin 名下一条方向都看不到
    （文献都在 member-a 名下），S1 的「按方向分区」在最常用的账号上完全不可见。
    放宽后所有人能看，但 `can_edit` 标出「这条我能不能改」——
    否则前端显示编辑入口、点下去 404，用户会以为坏了。
    """
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="other@imut.edu.cn")
    project = _create_project(client, bearer(owner), name="金融 · 政策与企业行为")

    seen = client.get(PROJECTS, headers=bearer(other)).json()["items"]
    assert [item["id"] for item in seen] == [project["id"]]
    assert seen[0]["can_edit"] is False

    mine = client.get(PROJECTS, headers=bearer(owner)).json()["items"]
    assert mine[0]["can_edit"] is True


def test_admin_can_see_and_edit_any_project(client, make_user, bearer):
    """管理员对任何方向都有 `can_edit`，并能真的改名（与文献的 can_modify 口径一致）。"""
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    admin = make_user(role=UserRole.admin, email="admin@imut.edu.cn")
    project = _create_project(client, bearer(owner))

    listed = client.get(PROJECTS, headers=bearer(admin)).json()["items"]
    assert listed[0]["can_edit"] is True

    resp = client.patch(
        f"{PROJECTS}/{project['id']}", headers=bearer(admin), json={"name": "管理员改的名"}
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "管理员改的名"


def test_document_count_only_counts_visible_documents(client, make_user, bearer):
    """方向数字只算「当前用户可见」的文献 —— 与 /documents 列表口径一致。

    放宽方向可见性后，如果不按可见范围计数，成员会看到「金融方向 107 篇」，
    点进去只有 3 篇（其余是他人的 private），数字与列表对不上。
    """
    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="other@imut.edu.cn")
    owner_headers = bearer(owner)
    project = _create_project(client, owner_headers)
    _import(client, owner_headers, title="私有文献", project_id=project["id"])

    # 把这篇改成私有：别人看不见，计数应为 0
    doc_id = client.get(DOCS, headers=owner_headers).json()["items"][0]["id"]
    assert client.patch(
        f"{DOCS}/{doc_id}", headers=owner_headers, json={"visibility": "private"}
    ).status_code == 200

    seen = client.get(PROJECTS, headers=bearer(other)).json()["items"][0]
    assert seen["document_count"] == 0
    assert seen["can_edit"] is False

    own = client.get(PROJECTS, headers=owner_headers).json()["items"][0]
    assert own["document_count"] == 1


def test_document_payload_exposes_project_id(client, make_user, bearer):
    """列表与详情都要带 `project_id`（原先只有过滤参数，读模型漏了这个字段）。

    缺字段的后果：前端无法显示「这篇属于哪个方向」，只能靠切换方向去猜；
    导出脚本也拿不到归属，得逐条再查一次。
    """
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    project = _create_project(client, headers)
    doc = _import(client, headers, title="带归属的文献", project_id=project["id"])["created"][0]
    _import(client, headers, title="未分类的文献")

    listed = {
        item["title"]: item for item in client.get(DOCS, headers=headers).json()["items"]
    }
    assert listed["带归属的文献"]["project_id"] == project["id"]
    assert listed["未分类的文献"]["project_id"] is None

    detail = client.get(f"{DOCS}/{doc['id']}", headers=headers).json()
    assert detail["project_id"] == project["id"]


def test_same_file_uploaded_by_another_user_is_reported_as_duplicate(
    client, make_user, bearer, monkeypatch
):
    """跨用户上传同一份 PDF 要提示「文件指纹相同」。

    原实现跨用户只比标题/DOI，而 PDF 标题经常抽错（首页基金标注、双栏摘要句），
    两个条件同时落空就静默多存一份。同一份字节是唯一确定的判据。
    """
    from app.services.metadata import PaperMetadata as Meta

    owner = make_user(role=UserRole.member, email="owner@imut.edu.cn")
    other = make_user(role=UserRole.member, email="other@imut.edu.cn")

    # 两次都抽到「错的」标题，确保判重不是靠标题命中
    monkeypatch.setattr(
        "app.api.v1.library.extract_pdf_metadata",
        lambda _path, **_kwargs: Meta(title="国家社会科学基金重大项目", year=2025, confidence=0.5),
    )

    pdf_bytes = b"%PDF-1.4 same bytes across two users"
    first = client.post(
        f"{DOCS}/upload",
        headers=bearer(owner),
        files={"file": ("a.pdf", pdf_bytes, "application/pdf")},
        data={"visibility": "private"},
    )
    assert first.status_code == 201, first.text

    second = client.post(
        f"{DOCS}/upload",
        headers=bearer(other),
        files={"file": ("b.pdf", pdf_bytes, "application/pdf")},
        data={"visibility": "private"},
    )
    assert second.status_code == 201, second.text
    body = second.json()
    assert body["possible_duplicates"][0]["reason"] == "file_hash"
    # 对方是私有文献：可以提示「同一份文件已存在」，但不暴露是谁
    assert body["possible_duplicates"][0]["owner_display_name"] is None
    assert body["possible_duplicates"][0]["is_owned_by_requester"] is False


def test_import_with_deleted_project_creates_nothing(client, make_user, bearer):
    """带一个不存在（或越权）的方向导入 → 404，且**不能**留下孤儿文献。

    2026-12-21 终验补：原流程先落库 commit、后校验方向 —— 方向 404 时文献已经建出来了
    （实测库里多出 1 篇「E2E 撤销测试文献-1」）。现在校验挪到落库之前。
    """
    user = make_user(role=UserRole.member)
    headers = bearer(user)
    before = client.get(DOCS, headers=headers).json()["total"]

    resp = client.post(
        f"{DOCS}/import",
        headers=headers,
        json={
            "source_type": "manual",
            "items": [{"title": "带幽灵方向的文献", "authors": ["张三"], "year": 2026}],
            "project_id": str(uuid.uuid4()),
        },
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "PROJECT_NOT_FOUND"
    assert client.get(DOCS, headers=headers).json()["total"] == before
