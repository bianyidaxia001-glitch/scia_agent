"""参考文献导出接口（C-1）的用例。

格式正确性由 test_citation_format.py 覆盖，这里只验证接口层：
鉴权、可见性、空选择、响应头。
"""

from __future__ import annotations

EXPORT = "/api/v1/library/citations/export"


def test_export_gbt7714(client, make_document, make_user, bearer):
    user = make_user(email="cite-export@example.com")
    document = make_document(owner=user, title="激光熔覆致密度研究")

    response = client.post(
        EXPORT,
        headers=bearer(user),
        json={"document_ids": [str(document.id)], "style": "gbt7714"},
    )

    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]
    assert "激光熔覆致密度研究" in response.text
    # 中文不能乱码
    assert "charset=utf-8" in response.headers["content-type"].lower()


def test_export_bibtex_media_type(client, make_document, make_user, bearer):
    user = make_user(email="cite-export-bib@example.com")
    document = make_document(owner=user, title="BibTeX 导出测试")

    response = client.post(
        EXPORT,
        headers=bearer(user),
        json={"document_ids": [str(document.id)], "style": "bibtex"},
    )

    assert response.status_code == 200
    assert "bibtex" in response.headers["content-type"]
    assert response.text.startswith("@article{")


def test_export_empty_selection_is_422(client, make_user, bearer):
    user = make_user(email="cite-export-empty@example.com")
    response = client.post(
        EXPORT, headers=bearer(user), json={"document_ids": [], "style": "apa"}
    )
    # 空数组在 schema 层就被拦下（min_length=1）
    assert response.status_code == 422


def test_export_rejects_invisible_document(client, make_document, make_user, bearer):
    owner = make_user(email="cite-export-owner@example.com")
    other = make_user(email="cite-export-other@example.com")
    document = make_document(owner=owner, title="他人私有文献", visibility="private")

    response = client.post(
        EXPORT,
        headers=bearer(other),
        json={"document_ids": [str(document.id)], "style": "ieee"},
    )
    assert response.status_code == 404


def test_export_requires_auth(client, make_document, make_user):
    user = make_user(email="cite-export-noauth@example.com")
    document = make_document(owner=user, title="未登录导出")

    response = client.post(
        EXPORT, json={"document_ids": [str(document.id)], "style": "apa"}
    )
    assert response.status_code == 401
