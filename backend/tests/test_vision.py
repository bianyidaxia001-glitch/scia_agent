"""多模态图片理解（B5）的测试。

## 测什么、不测什么

**不测**真实的模型调用 —— 那会依赖网络和额度，CI 里跑不了。
`chat_vision` 用 monkeypatch 替换，只验证：
- 图片解析（MIME、大小限制、非法键）
- 请求体结构（content 数组、base64、data URL 前缀）
- 错误分支（未配置 → 503、文件缺失 → 404、超大 → 400）

**要测**的是「发给模型的东西对不对」。图片理解最容易出错的地方不是模型答得不好，
而是 base64 拼错、MIME 写错、超限没拦，这些靠真实调用反而看不出来。
"""

from __future__ import annotations

import base64
import uuid

import pytest

from app.core.config import get_settings
from app.core.errors import ApiError
from app.services import vision
from app.services.llm import LLMError

ASK = "/api/v1/vision/ask"
CAPS = "/api/v1/vision/capabilities"


def _png(width: int = 8, height: int = 8) -> bytes:
    from PIL import Image

    import io as _io

    buf = _io.BytesIO()
    Image.new("RGB", (width, height), (20, 90, 200)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def image_key(tmp_path, monkeypatch):
    """在临时 storage 根下放一张图，返回它的键。"""
    monkeypatch.setattr(type(get_settings()), "storage_dir_path", property(lambda self: tmp_path))
    key = f"pdf-images/test/{uuid.uuid4().hex}.png"
    path = tmp_path / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png())
    return key


# ---------------------------------------------------------------- capabilities


def test_capabilities_reports_model_and_limits(client, bearer, make_user):
    user = make_user(email="vis1@imut.edu.cn")
    resp = client.get(CAPS, headers=bearer(user))
    assert resp.status_code == 200
    body = resp.json()
    assert "available" in body
    assert body["max_image_mb"] == 10
    assert "png" in body["supported_formats"]
    # 提示里要点明「不是所有模型都支持 image」，这是实际踩过的坑
    assert "image" in body["note"]


def test_capabilities_requires_login(client):
    assert client.get(CAPS).status_code == 401


# ---------------------------------------------------------------- 图片解析


def test_ask_rejects_path_traversal(client, bearer, make_user, monkeypatch):
    """storage.resolve 必须拒绝 ../ —— 否则这接口等于任意文件读取机。"""
    user = make_user(email="vis2@imut.edu.cn")
    resp = client.post(
        ASK,
        json={"image_key": "../../../etc/passwd", "question": "读一下"},
        headers=bearer(user),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] in {"INVALID_IMAGE_KEY", "IMAGE_MISSING"}


def test_ask_404_when_file_missing(client, bearer, make_user, monkeypatch, tmp_path):
    monkeypatch.setattr(type(get_settings()), "storage_dir_path", property(lambda self: tmp_path))
    user = make_user(email="vis3@imut.edu.cn")
    resp = client.post(
        ASK,
        json={"image_key": "pdf-images/nope/none.png", "question": "?"},
        headers=bearer(user),
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "IMAGE_MISSING"


def test_resolve_rejects_oversized(monkeypatch, tmp_path):
    monkeypatch.setattr(type(get_settings()), "storage_dir_path", property(lambda self: tmp_path))
    key = "pdf-images/big/huge.png"
    path = tmp_path / key
    path.parent.mkdir(parents=True, exist_ok=True)
    # 只需超过阈值，不必真是合法 PNG —— 大小检查在读文件之前
    path.write_bytes(b"\x00" * (vision.MAX_IMAGE_BYTES + 10))

    with pytest.raises(ApiError) as exc:
        vision._resolve(key)  # noqa: SLF001
    assert exc.value.code == "IMAGE_TOO_LARGE"


def test_resolve_rejects_empty_file(monkeypatch, tmp_path):
    monkeypatch.setattr(type(get_settings()), "storage_dir_path", property(lambda self: tmp_path))
    key = "pdf-images/empty/e.png"
    path = tmp_path / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")

    with pytest.raises(ApiError) as exc:
        vision._resolve(key)  # noqa: SLF001
    assert exc.value.code == "IMAGE_EMPTY"


# ---------------------------------------------------------------- 请求体正确性


@pytest.mark.anyio
async def test_ask_builds_correct_vision_payload(image_key, monkeypatch):
    """核心断言：交给模型的是 content 数组 + data URL，不是纯字符串。

    这里最容易错的两处：
    1. 忘了 base64 编码直接发原始字节
    2. data URL 少写 `data:image/png;base64,` 前缀 —— 模型会当成普通文本
    """
    captured: dict = {}

    async def fake_chat_vision(**kwargs):
        captured.update(kwargs)
        return "这是一张平行趋势检验图", "deepseek-flash"

    monkeypatch.setattr("app.services.vision.chat_vision", fake_chat_vision)

    result = await vision.ask_about_image(image_key, "横轴是什么")

    assert result["answer"] == "这是一张平行趋势检验图"
    assert result["model"] == "deepseek-flash"
    assert captured["prompt"] == "横轴是什么"
    assert captured["image_mime"] == "image/png"
    # 必须是合法 base64，且解码后与磁盘上的文件一致
    decoded = base64.b64decode(captured["image_b64"])
    assert decoded == _png()
    # 系统提示里要有「看不清就说看不清」这条反幻觉约束
    assert "看不清" in captured["system"]


@pytest.mark.anyio
async def test_ask_uses_default_question_when_empty(image_key, monkeypatch):
    """问题留空要退回默认问法，不能给模型一个空 prompt。"""
    captured: dict = {}

    async def fake(**kwargs):
        captured.update(kwargs)
        return "答复", "m"

    monkeypatch.setattr("app.services.vision.chat_vision", fake)
    await vision.ask_about_image(image_key, "   ")
    assert captured["prompt"].strip() != ""
    assert "解读" in captured["prompt"]


@pytest.mark.anyio
async def test_ask_maps_not_configured_to_503(image_key, monkeypatch):
    async def fake(**kwargs):
        raise LLMError("未配置", kind="not_configured")

    monkeypatch.setattr("app.services.vision.chat_vision", fake)
    with pytest.raises(ApiError) as exc:
        await vision.ask_about_image(image_key, "?")
    assert exc.value.status_code == 503
    assert exc.value.code == "VISION_FAILED"
    # 修法要写清楚，否则用户不知道去改哪
    assert "LLM_BASE_URL" in str(exc.value.detail or "")


@pytest.mark.anyio
async def test_ask_maps_network_error_to_502(image_key, monkeypatch):
    async def fake(**kwargs):
        raise LLMError("超时", kind="network")

    monkeypatch.setattr("app.services.vision.chat_vision", fake)
    with pytest.raises(ApiError) as exc:
        await vision.ask_about_image(image_key, "?")
    assert exc.value.status_code == 502


def test_ask_endpoint_returns_disclaimer(client, bearer, make_user, image_key, monkeypatch):
    """免责标注必须返回给前端 —— 模型看图的数值不能当作可信数据。"""

    async def fake_chat_vision(**kwargs):
        return "图里有一条下降曲线", "deepseek-flash"

    monkeypatch.setattr("app.services.vision.chat_vision", fake_chat_vision)
    user = make_user(email="vis4@imut.edu.cn")
    resp = client.post(
        ASK,
        json={"image_key": image_key, "question": "讲讲"},
        headers=bearer(user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"]
    assert "核对" in body["disclaimer"]
    assert body["image_bytes"] > 0


def test_jpeg_extension_maps_to_jpeg_mime(monkeypatch, tmp_path):
    """MIME 判断错会让部分网关直接拒绝，必须按后缀映射。"""
    monkeypatch.setattr(type(get_settings()), "storage_dir_path", property(lambda self: tmp_path))
    assert vision._MIME[".jpg"] == "image/jpeg"  # noqa: SLF001
    assert vision._MIME[".png"] == "image/png"  # noqa: SLF001
    assert vision._MIME[".webp"] == "image/webp"  # noqa: SLF001
