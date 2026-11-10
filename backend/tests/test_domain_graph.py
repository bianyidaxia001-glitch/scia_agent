"""知识图谱实体模块与双向链接用例（FR5.3 增强）。

覆盖点：
- 实体模块：新建（409 去重）、详情计数、改名/改属性（409 冲突）、删除（级联关系）；
- 权限：会员不可新建/修改/删除/建关系/锁定/管理映射（403）；
- 双向链接：A→B 与 B→A 同时存在时两端都标 `bidirectional=true`；
- 反向链接视图按来源实体聚合；
- 合并：关系改挂、重复三元组与自环丢弃、计数合并、类型不一致拒绝；
- 关系维护：重复三元组 409、自环 400、删除后 404；
- **人工锁定**：锁定实体/关系后重建图谱仍保留，未锁定的被清理；
- **合并映射**：合并写入映射并锁定目标，语料重新抽出同名 source 时重建会再次合并，映射可取消。
"""

from __future__ import annotations

from app.models.user import UserRole

GRAPH = "/api/v1/domain/graph"


def _create_entity(client, headers, *, entity_type: str, name: str, attributes: dict | None = None):
    payload: dict = {"entity_type": entity_type, "display_name": name}
    if attributes is not None:
        payload["attributes"] = attributes
    return client.post(f"{GRAPH}/entities", headers=headers, json=payload)


def _create_relation(client, headers, *, subject_id: str, predicate: str, object_id: str, **extra):
    return client.post(
        f"{GRAPH}/relations",
        headers=headers,
        json={"subject_id": subject_id, "predicate": predicate, "object_id": object_id, **extra},
    )


# ---------------- 实体模块 ----------------


def test_create_entity_and_detail(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)

    created = _create_entity(client, headers, entity_type="material", name="Ti-6Al-4V 钛合金")
    assert created.status_code == 201
    entity = created.json()
    assert entity["entity_type"] == "material"
    assert entity["display_name"] == "Ti-6Al-4V 钛合金"

    detail = client.get(f"{GRAPH}/entities/{entity['id']}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["outgoing_count"] == 0
    assert body["incoming_count"] == 0
    assert body["bidirectional_count"] == 0
    assert body["degree"] == 0
    assert body["entity"]["name"] == "Ti-6Al-4V 钛合金"


def test_create_entity_rejects_duplicate_with_existing_id(client, make_user, bearer):
    """同类型同名重复时必须明确 409 并告知已有实体，便于用户改用合并。"""
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)

    first = _create_entity(client, headers, entity_type="defect", name="孔隙")
    assert first.status_code == 201

    again = _create_entity(client, headers, entity_type="defect", name="孔隙")
    assert again.status_code == 409
    body = again.json()
    assert body["code"] == "ENTITY_EXISTS"
    assert body["detail"]["entity_id"] == first.json()["id"]

    # 不同类型同名允许（材料「孔隙」与缺陷「孔隙」是不同实体）
    other_type = _create_entity(client, headers, entity_type="material", name="孔隙")
    assert other_type.status_code == 201


def test_create_entity_requires_admin(client, make_user, bearer):
    member = make_user()
    response = _create_entity(client, bearer(member), entity_type="material", name="会员不该能建")
    assert response.status_code == 403


def test_update_entity_name_and_attributes(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)

    entity = _create_entity(
        client, headers, entity_type="process", name="LPBF", attributes={"family": "pbf"}
    ).json()

    updated = client.patch(
        f"{GRAPH}/entities/{entity['id']}",
        headers=headers,
        json={"display_name": "激光粉末床熔融（LPBF）", "attributes": {"family": "pbf", "abbr": "LPBF"}},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["display_name"] == "激光粉末床熔融（LPBF）"
    assert body["attributes"]["abbr"] == "LPBF"

    # 空请求体 → 明确报错而不是静默成功
    empty = client.patch(f"{GRAPH}/entities/{entity['id']}", headers=headers, json={})
    assert empty.status_code == 400
    assert empty.json()["code"] == "NO_CHANGES"


def test_update_entity_conflicts_with_existing_name(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    first = _create_entity(client, headers, entity_type="property", name="致密度").json()
    second = _create_entity(client, headers, entity_type="property", name="抗拉强度").json()

    conflict = client.patch(
        f"{GRAPH}/entities/{second['id']}", headers=headers, json={"display_name": "致密度"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["entity_id"] == first["id"]


def test_delete_entity_cascades_relations(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    material = _create_entity(client, headers, entity_type="material", name="316L").json()
    defect = _create_entity(client, headers, entity_type="defect", name="未熔合").json()
    _create_relation(
        client, headers, subject_id=material["id"], predicate="exhibits_defect", object_id=defect["id"]
    )

    removed = client.delete(f"{GRAPH}/entities/{material['id']}", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["detail"]["relations_removed"] == 1

    assert client.get(f"{GRAPH}/entities/{material['id']}", headers=headers).status_code == 404
    # 对端实体仍在，且其反向链接已归零
    links = client.get(f"{GRAPH}/entities/{defect['id']}/links", headers=headers).json()
    assert links["backward"] == []


# ---------------- 双向链接 ----------------


def test_bidirectional_links_are_marked_on_both_directions(client, make_user, bearer):
    """A→B 与 B→A 同时存在时，两端都应标记 bidirectional=true。"""
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    parameter = _create_entity(client, headers, entity_type="parameter", name="扫描速度").json()
    defect = _create_entity(client, headers, entity_type="defect", name="球化").json()

    forward = _create_relation(
        client,
        headers,
        subject_id=parameter["id"],
        predicate="influences",
        object_id=defect["id"],
        polarity=1,
        note="扫描速度升高加剧球化",
    )
    assert forward.status_code == 201

    reverse = _create_relation(
        client,
        headers,
        subject_id=defect["id"],
        predicate="influences",
        object_id=parameter["id"],
        polarity=-1,
        note="球化反过来限制扫描速度上限",
    )
    assert reverse.status_code == 201

    param_links = client.get(f"{GRAPH}/entities/{parameter['id']}/links", headers=headers).json()
    assert param_links["bidirectional_count"] == 1
    assert [item["direction"] for item in param_links["forward"]] == ["out"]
    assert param_links["forward"][0]["bidirectional"] is True
    assert [item["direction"] for item in param_links["backward"]] == ["in"]
    assert param_links["backward"][0]["bidirectional"] is True
    # 关系证据随链接返回，前端可展示「为什么有这条边」
    assert param_links["forward"][0]["evidence"][0]["note"] == "扫描速度升高加剧球化"
    assert param_links["forward"][0]["other"]["name"] == "球化"

    defect_links = client.get(f"{GRAPH}/entities/{defect['id']}/links", headers=headers).json()
    assert defect_links["bidirectional_count"] == 1
    assert defect_links["forward"][0]["bidirectional"] is True
    assert defect_links["backward"][0]["bidirectional"] is True

    detail = client.get(f"{GRAPH}/entities/{parameter['id']}", headers=headers).json()
    assert detail["outgoing_count"] == 1
    assert detail["incoming_count"] == 1
    assert detail["degree"] == 1


def test_single_direction_is_not_marked_bidirectional(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    process = _create_entity(client, headers, entity_type="process", name="SLM").json()
    parameter = _create_entity(client, headers, entity_type="parameter", name="激光功率").json()
    _create_relation(
        client, headers, subject_id=process["id"], predicate="has_parameter", object_id=parameter["id"]
    )

    links = client.get(f"{GRAPH}/entities/{parameter['id']}/links", headers=headers).json()
    assert links["bidirectional_count"] == 0
    assert links["backward"][0]["bidirectional"] is False


def test_backlinks_view_groups_by_source_entity(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    target = _create_entity(client, headers, entity_type="defect", name="裂纹").json()
    material = _create_entity(client, headers, entity_type="material", name="IN718").json()
    parameter = _create_entity(client, headers, entity_type="parameter", name="层厚").json()

    _create_relation(
        client, headers, subject_id=material["id"], predicate="exhibits_defect", object_id=target["id"]
    )
    _create_relation(
        client, headers, subject_id=parameter["id"], predicate="influences", object_id=target["id"]
    )
    # 反向边：让「层厚」构成双向链接
    _create_relation(
        client, headers, subject_id=target["id"], predicate="influences", object_id=parameter["id"]
    )

    backlinks = client.get(f"{GRAPH}/entities/{target['id']}/backlinks", headers=headers).json()
    assert backlinks["backlink_count"] == 2
    assert backlinks["bidirectional_count"] == 1
    sources = {item["entity"]["name"]: item for item in backlinks["backlinks"]}
    assert set(sources) == {"IN718", "层厚"}
    assert sources["层厚"]["bidirectional"] is True
    assert sources["IN718"]["bidirectional"] is False
    assert sources["IN718"]["relations"][0]["predicate"] == "exhibits_defect"


def test_relation_duplicate_self_loop_and_unknown(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    a = _create_entity(client, headers, entity_type="parameter", name="扫描间距").json()
    b = _create_entity(client, headers, entity_type="property", name="孔隙率").json()

    first = _create_relation(
        client, headers, subject_id=a["id"], predicate="influences", object_id=b["id"]
    )
    assert first.status_code == 201
    duplicate = _create_relation(
        client, headers, subject_id=a["id"], predicate="influences", object_id=b["id"]
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "RELATION_EXISTS"

    self_loop = _create_relation(
        client, headers, subject_id=a["id"], predicate="influences", object_id=a["id"]
    )
    assert self_loop.status_code == 400
    assert self_loop.json()["code"] == "SELF_LOOP"

    unknown_type = client.post(
        f"{GRAPH}/entities",
        headers=headers,
        json={"entity_type": "not-a-type", "display_name": "x"},
    )
    assert unknown_type.status_code == 422
    assert unknown_type.json()["code"] == "VALIDATION_ERROR"

    unknown_predicate = _create_relation(
        client, headers, subject_id=a["id"], predicate="not-a-predicate", object_id=b["id"]
    )
    assert unknown_predicate.status_code == 422


def test_relation_delete_and_missing_relation(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    a = _create_entity(client, headers, entity_type="process", name="DED").json()
    b = _create_entity(client, headers, entity_type="property", name="残余应力").json()
    relation = _create_relation(
        client, headers, subject_id=a["id"], predicate="has_property", object_id=b["id"]
    ).json()

    deleted = client.delete(f"{GRAPH}/relations/{relation['detail']['relation_id']}", headers=headers)
    assert deleted.status_code == 200

    missing = client.delete(f"{GRAPH}/relations/{relation['detail']['relation_id']}", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["code"] == "RELATION_NOT_FOUND"

    links = client.get(f"{GRAPH}/entities/{a['id']}/links", headers=headers).json()
    assert links["forward"] == []


def test_member_cannot_mutate_graph(client, make_user, bearer):
    admin = make_user(email="admin-graph@imut.edu.cn", role=UserRole.admin)
    member = make_user(email="member-graph@imut.edu.cn")
    entity = _create_entity(
        client, bearer(admin), entity_type="material", name="AlSi10Mg"
    ).json()

    member_headers = bearer(member)
    assert (
        _create_entity(client, member_headers, entity_type="material", name="禁用").status_code == 403
    )
    assert (
        client.patch(
            f"{GRAPH}/entities/{entity['id']}", headers=member_headers, json={"display_name": "改"}
        ).status_code
        == 403
    )
    assert client.delete(f"{GRAPH}/entities/{entity['id']}", headers=member_headers).status_code == 403
    assert (
        _create_relation(
            client,
            member_headers,
            subject_id=entity["id"],
            predicate="has_property",
            object_id=entity["id"],
        ).status_code
        == 403
    )
    # 读取不受限
    assert client.get(f"{GRAPH}/entities/{entity['id']}", headers=member_headers).status_code == 200


# ---------------- 合并 ----------------


def test_merge_entities_moves_relations_and_dedupes(client, make_user, bearer):
    """合并后：新边改挂到目标、重复三元组丢弃并并入支持度、属性合并、源实体删除。"""
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)

    target = _create_entity(
        client, headers, entity_type="material", name="Ti64", attributes={"grade": "5"}
    ).json()
    source = _create_entity(
        client, headers, entity_type="material", name="Ti-6Al-4V", attributes={"abbr": "TC4"}
    ).json()
    defect = _create_entity(client, headers, entity_type="defect", name="气孔").json()

    # 目标已有 target→defect
    _create_relation(
        client, headers, subject_id=target["id"], predicate="exhibits_defect", object_id=defect["id"]
    )
    # 源也有 source→defect（合并后与上面重复 → 应丢弃并并入支持度）
    _create_relation(
        client, headers, subject_id=source["id"], predicate="exhibits_defect", object_id=defect["id"]
    )
    # 源还有一条独有的 defect→source（合并后变成 defect→target，保留）
    _create_relation(
        client, headers, subject_id=defect["id"], predicate="influences", object_id=source["id"]
    )

    merged = client.post(
        f"{GRAPH}/entities/{target['id']}/merge", headers=headers, json={"source_id": source["id"]}
    )
    assert merged.status_code == 200
    detail = merged.json()["detail"]
    assert detail["relations_moved"] == 1
    assert detail["relations_dropped"] == 1

    # 源实体已删除
    assert client.get(f"{GRAPH}/entities/{source['id']}", headers=headers).status_code == 404

    target_links = client.get(f"{GRAPH}/entities/{target['id']}/links", headers=headers).json()
    predicates = {(item["predicate"], item["other"]["name"]) for item in target_links["forward"]}
    assert ("exhibits_defect", "气孔") in predicates
    # 重复边只保留一条，且支持度被合并
    duplicate_edges = [
        item
        for item in target_links["forward"]
        if item["predicate"] == "exhibits_defect" and item["other"]["name"] == "气孔"
    ]
    assert len(duplicate_edges) == 1
    assert duplicate_edges[0]["support_count"] == 2
    # 属性合并：目标为主、源补齐
    assert target_links["attributes"] == {"grade": "5", "abbr": "TC4"}


def test_merge_rejects_same_or_different_type(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    a = _create_entity(client, headers, entity_type="material", name="GH4169").json()
    b = _create_entity(client, headers, entity_type="process", name="EBM").json()

    same = client.post(f"{GRAPH}/entities/{a['id']}/merge", headers=headers, json={"source_id": a["id"]})
    assert same.status_code == 400
    assert same.json()["code"] == "SAME_ENTITY"

    mismatch = client.post(
        f"{GRAPH}/entities/{a['id']}/merge", headers=headers, json={"source_id": b["id"]}
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["code"] == "TYPE_MISMATCH"


def test_graph_entity_endpoints_require_authentication(client):
    assert client.get(f"{GRAPH}/entities/00000000-0000-0000-0000-000000000000").status_code == 401
    assert client.post(f"{GRAPH}/entities", json={"entity_type": "material", "display_name": "x"}).status_code == 401
    assert client.post(f"{GRAPH}/relations", json={}).status_code == 401


# ---------------- 人工锁定（重建图谱后保留） ----------------


def _rebuild(client, headers) -> dict:
    """重建图谱：测试环境无文献，等价于「清空派生数据 + 套用锁定与映射」。"""
    response = client.post(f"{GRAPH}/build", headers=headers)
    assert response.status_code == 200
    return response.json()


def test_locked_entity_survives_rebuild_but_unlocked_is_removed(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)

    locked = _create_entity(
        client, headers, entity_type="material", name="Ti-6Al-4V（人工）", attributes={"grade": "5"}
    ).json()
    unlocked = _create_entity(client, headers, entity_type="defect", name="临时缺陷").json()

    lock_resp = client.post(
        f"{GRAPH}/entities/{locked['id']}/lock",
        headers=headers,
        json={"locked": True, "note": "人工核对过的材料命名"},
    )
    assert lock_resp.status_code == 200
    assert lock_resp.json()["locked"] is True
    assert lock_resp.json()["lock_note"] == "人工核对过的材料命名"

    result = _rebuild(client, headers)
    assert result["locked_entities_preserved"] == 1

    survived = client.get(f"{GRAPH}/entities/{locked['id']}", headers=headers)
    assert survived.status_code == 200
    assert survived.json()["entity"]["locked"] is True
    # 人工属性未被派生数据覆盖
    assert survived.json()["attributes"] == {"grade": "5"}

    assert client.get(f"{GRAPH}/entities/{unlocked['id']}", headers=headers).status_code == 404


def test_locked_relation_survives_rebuild(client, make_user, bearer):
    """两端实体与关系都锁定 → 重建后关系仍在；端点消失则如实计入 dropped。"""
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    subject = _create_entity(client, headers, entity_type="parameter", name="扫描速度（人工）").json()
    obj = _create_entity(client, headers, entity_type="defect", name="球化（人工）").json()
    relation = _create_relation(
        client, headers, subject_id=subject["id"], predicate="influences", object_id=obj["id"], polarity=1
    ).json()
    relation_id = relation["detail"]["relation_id"]

    for entity_id in (subject["id"], obj["id"]):
        assert (
            client.post(
                f"{GRAPH}/entities/{entity_id}/lock", headers=headers, json={"locked": True}
            ).status_code
            == 200
        )

    links_before = client.get(f"{GRAPH}/entities/{subject['id']}/links", headers=headers).json()
    assert links_before["forward"][0]["locked"] is True

    result = _rebuild(client, headers)
    assert result["locked_relations_restored"] == 1
    assert result["locked_relations_dropped"] == 0

    links_after = client.get(f"{GRAPH}/entities/{subject['id']}/links", headers=headers).json()
    assert len(links_after["forward"]) == 1
    restored = links_after["forward"][0]
    assert restored["locked"] is True
    assert restored["predicate"] == "influences"
    assert restored["polarity"] == 1
    assert restored["other"]["name"] == "球化（人工）"
    assert relation_id  # 关系 id 会重建，不要求相等；此处仅表明旧 id 已知


def test_locked_relation_is_dropped_when_endpoint_unlocked(client, make_user, bearer):
    """只锁关系不锁端点：重建后端点消失 → 关系如实记为 dropped，不静默保留悬空边。"""
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    a = _create_entity(client, headers, entity_type="process", name="SLM（临时）").json()
    b = _create_entity(client, headers, entity_type="property", name="致密度（临时）").json()
    relation = _create_relation(
        client, headers, subject_id=a["id"], predicate="has_property", object_id=b["id"]
    ).json()

    result = _rebuild(client, headers)
    assert result["locked_relations_restored"] == 0
    assert result["locked_relations_dropped"] == 1
    assert client.get(f"{GRAPH}/entities/{a['id']}", headers=headers).status_code == 404
    assert relation["detail"]["relation_id"]


def test_lock_entity_rejects_no_change_and_unknown(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    entity = _create_entity(client, headers, entity_type="material", name="316L（人工）").json()

    assert (
        client.post(f"{GRAPH}/entities/{entity['id']}/lock", headers=headers, json={"locked": False}).status_code
        == 400
    )
    assert (
        client.post(
            f"{GRAPH}/entities/{entity['id']}/lock",
            headers=headers,
            json={"locked": True},
        ).status_code
        == 200
    )
    twice = client.post(
        f"{GRAPH}/entities/{entity['id']}/lock", headers=headers, json={"locked": True}
    )
    assert twice.status_code == 400
    assert twice.json()["code"] == "NO_CHANGES"

    unknown = client.post(
        f"{GRAPH}/entities/00000000-0000-0000-0000-000000000000/lock",
        headers=headers,
        json={"locked": True},
    )
    assert unknown.status_code == 404


def test_relation_lock_toggle_and_unknown_relation(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    a = _create_entity(client, headers, entity_type="parameter", name="激光功率（人工）").json()
    b = _create_entity(client, headers, entity_type="defect", name="气孔（人工）").json()
    relation = _create_relation(
        client, headers, subject_id=a["id"], predicate="influences", object_id=b["id"]
    ).json()
    relation_id = relation["detail"]["relation_id"]

    unlocked = client.post(
        f"{GRAPH}/relations/{relation_id}/lock", headers=headers, json={"locked": False}
    )
    assert unlocked.status_code == 200
    assert unlocked.json()["detail"]["locked"] is False

    locked = client.post(
        f"{GRAPH}/relations/{relation_id}/lock", headers=headers, json={"locked": True}
    )
    assert locked.status_code == 200
    assert locked.json()["detail"]["locked"] is True

    missing = client.post(
        f"{GRAPH}/relations/00000000-0000-0000-0000-000000000000/lock",
        headers=headers,
        json={"locked": True},
    )
    assert missing.status_code == 404


# ---------------- 合并映射（跨重建生效） ----------------


def test_merge_records_mapping_locks_target_and_reapplies_on_rebuild(
    client, db, make_user, bearer, make_document
):
    """合并 → 写入映射并锁定目标；语料再次抽出同名 source 时，重建会把它再次并入目标。

    这里用真实语料驱动重建（documents 中提到 TC4，规范名为 Ti-6Al-4V），
    而不是靠 API 手工建实体——因为重建会清理未锁定实体，只有语料抽出的实体才会再次出现。
    """
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    make_document(
        owner=admin,
        abstract="采用 TC4 钛合金粉末进行激光选区熔化，提高扫描速度后球化与未熔合增多。",
    )

    first = client.post(f"{GRAPH}/build", headers=headers)
    assert first.status_code == 200
    extracted = client.get(
        f"{GRAPH}/entities", headers=headers, params={"keyword": "Ti-6Al-4V"}
    ).json()
    assert extracted, "语料应抽出 Ti-6Al-4V 实体"
    source = extracted[0]

    target = _create_entity(client, headers, entity_type="material", name="Ti64（人工规范名）").json()
    merged = client.post(
        f"{GRAPH}/entities/{target['id']}/merge",
        headers=headers,
        json={"source_id": source["id"], "note": "同一材料的不同写法，统一到人工规范名"},
    )
    assert merged.status_code == 200
    assert merged.json()["detail"]["target_locked"] is True

    mappings = client.get(f"{GRAPH}/merges", headers=headers).json()
    assert len(mappings) == 1
    assert mappings[0]["source_display_name"] == "Ti-6Al-4V"
    assert mappings[0]["target_display_name"] == "Ti64（人工规范名）"
    assert mappings[0]["note"] == "同一材料的不同写法，统一到人工规范名"

    # 重建：语料再次抽出 Ti-6Al-4V → 合并映射把它并回目标
    second = client.post(f"{GRAPH}/build", headers=headers)
    assert second.status_code == 200
    rebuilt = second.json()
    assert rebuilt["merge_mappings_applied"] == 1
    assert rebuilt["locked_entities_preserved"] >= 1

    remaining = client.get(
        f"{GRAPH}/entities", headers=headers, params={"keyword": "Ti-6Al-4V", "entity_type": "material"}
    ).json()
    names = [item["display_name"] for item in remaining]
    assert "Ti-6Al-4V" not in names, "重抽出的 source 应已被合并映射并回目标"
    assert client.get(f"{GRAPH}/entities/{target['id']}", headers=headers).status_code == 200
    assert len(client.get(f"{GRAPH}/merges", headers=headers).json()) == 1


def test_merge_mapping_can_be_cancelled_and_stops_applying(
    client, db, make_user, bearer, make_document
):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    make_document(
        owner=admin,
        abstract="316L 不锈钢粉末经激光选区熔化成形后，孔隙率随能量密度下降而升高。",
    )
    assert client.post(f"{GRAPH}/build", headers=headers).status_code == 200
    extracted = client.get(f"{GRAPH}/entities", headers=headers, params={"keyword": "316L"}).json()
    assert extracted, "语料应抽出 316L 实体"
    source = extracted[0]

    target = _create_entity(client, headers, entity_type="material", name="不锈钢 316L（人工）").json()
    client.post(
        f"{GRAPH}/entities/{target['id']}/merge", headers=headers, json={"source_id": source["id"]}
    )
    mapping_id = client.get(f"{GRAPH}/merges", headers=headers).json()[0]["id"]

    removed = client.delete(f"{GRAPH}/merges/{mapping_id}", headers=headers)
    assert removed.status_code == 200
    assert client.get(f"{GRAPH}/merges", headers=headers).json() == []

    # 取消后：重建时重新抽出的 316L 不再被自动合并
    rebuilt = client.post(f"{GRAPH}/build", headers=headers).json()
    assert rebuilt["merge_mappings_applied"] == 0
    remaining = client.get(f"{GRAPH}/entities", headers=headers, params={"keyword": "316L"}).json()
    assert any(item["display_name"] == "316L" for item in remaining)

    missing = client.delete(f"{GRAPH}/merges/{mapping_id}", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["code"] == "MAPPING_NOT_FOUND"


def test_graph_stats_reports_locks_and_mappings(client, make_user, bearer):
    admin = make_user(role=UserRole.admin)
    headers = bearer(admin)
    target = _create_entity(client, headers, entity_type="material", name="IN718").json()
    source = _create_entity(client, headers, entity_type="material", name="GH4169").json()
    client.post(
        f"{GRAPH}/entities/{target['id']}/merge", headers=headers, json={"source_id": source["id"]}
    )

    stats = client.get(f"{GRAPH}/stats", headers=headers).json()
    assert stats["locked_entities"] >= 1
    assert stats["merge_mappings"] == 1
    assert "人工锁定" in stats["note"]


def test_member_cannot_lock_or_manage_mappings(client, make_user, bearer):
    admin = make_user(email="admin-lock@imut.edu.cn", role=UserRole.admin)
    member = make_user(email="member-lock@imut.edu.cn")
    entity = _create_entity(client, bearer(admin), entity_type="material", name="AlSi10Mg（人工）").json()
    member_headers = bearer(member)

    assert (
        client.post(
            f"{GRAPH}/entities/{entity['id']}/lock", headers=member_headers, json={"locked": True}
        ).status_code
        == 403
    )
    assert client.get(f"{GRAPH}/merges", headers=member_headers).status_code == 403
    assert (
        client.delete(
            f"{GRAPH}/merges/00000000-0000-0000-0000-000000000000", headers=member_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{GRAPH}/relations/00000000-0000-0000-0000-000000000000/lock",
            headers=member_headers,
            json={"locked": True},
        ).status_code
        == 403
    )
    # 读取仍不受限
    assert client.get(f"{GRAPH}/entities/{entity['id']}", headers=member_headers).status_code == 200
