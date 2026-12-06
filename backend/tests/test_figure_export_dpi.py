"""PNG 写 dpi 接口（B5-11）的测试。

## 守三件事

1. **真的写进去了**：读回来的 PNG 头里 pHYs 是 300 dpi，不是 72。
   这条如果不测，接口返回 200 但 dpi 没改的情况完全可能 —— 用户要到投稿被退才发现。
2. **不重采样**：像素数一点不能变。重采样会让线条糊，而「清晰度」正是选 300dpi 的目的。
3. **不是任意文件通道**：HTML / 文本传进来必须 422。
   这个接口会把字节回显出去，不校验就是存储型 XSS 的构造。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

PNG_ENDPOINT = "/api/v1/figures/export/png"


def _png_bytes(width: int = 40, height: int = 30) -> bytes:
    """造一张真 PNG（纯色），不带 dpi 信息。"""
    image = Image.new("RGB", (width, height), (30, 90, 200))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _read_dpi(data: bytes) -> tuple[float, float] | None:
    """读 PNG 里记录的 dpi。没有 pHYs 时 Pillow 给的是 (0, 0)。"""
    image = Image.open(io.BytesIO(data))
    dpi = image.info.get("dpi")
    return dpi  # type: ignore[return-value]


class TestStampDpi:
    def test_writes_dpi(self, client, make_user, bearer):
        user = make_user(email="b511-a@imut.edu.cn")
        original = _png_bytes()

        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", original, "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/png"

        dpi = _read_dpi(response.content)
        assert dpi is not None, "接口返回的 PNG 里没有 dpi 信息"
        assert round(dpi[0]) == 300
        assert round(dpi[1]) == 300

    def test_pixels_unchanged(self, client, make_user, bearer):
        """**不重采样**：宽高必须与上传时一致。"""
        user = make_user(email="b511-b@imut.edu.cn")
        original = _png_bytes(width=2102, height=1182)

        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", original, "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 200
        image = Image.open(io.BytesIO(response.content))
        assert image.size == (2102, 1182)

    def test_600_dpi(self, client, make_user, bearer):
        user = make_user(email="b511-c@imut.edu.cn")
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", _png_bytes(), "image/png")},
            data={"dpi": "600"},
        )
        assert response.status_code == 200
        assert round((_read_dpi(response.content) or (0, 0))[0]) == 600

    def test_rejects_non_png(self, client, make_user, bearer):
        """**HTML 必须被拒** —— 这个接口会回显内容，不校验就是 XSS 通道。"""
        user = make_user(email="b511-d@imut.edu.cn")
        html = b"<html><script>alert(1)</script></html>"
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("x.png", html, "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "NOT_A_PNG"

    def test_rejects_jpeg(self, client, make_user, bearer):
        """JPEG 不需要写 dpi（它本来就有），且不该被这个接口接受。"""
        user = make_user(email="b511-e@imut.edu.cn")
        buffer = io.BytesIO()
        Image.new("RGB", (10, 10), (0, 0, 0)).save(buffer, format="JPEG")
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("x.png", buffer.getvalue(), "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "NOT_A_PNG"

    @pytest.mark.parametrize("dpi", ["0", "30", "5000"])
    def test_rejects_out_of_range_dpi(self, client, make_user, bearer, dpi):
        user = make_user(email=f"b511-f-{dpi}@imut.edu.cn")
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", _png_bytes(), "image/png")},
            data={"dpi": dpi},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "DPI_OUT_OF_RANGE"

    def test_rejects_empty(self, client, make_user, bearer):
        user = make_user(email="b511-g@imut.edu.cn")
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", b"", "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 422

    def test_truncated_png(self, client, make_user, bearer):
        """头对但内容截断 → 422，不是 500。"""
        user = make_user(email="b511-h@imut.edu.cn")
        truncated = _png_bytes()[:30]
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", truncated, "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code == 422
        assert response.json()["code"] in {"CORRUPT_PNG", "PNG_SAVE_FAILED"}

    def test_requires_auth(self, client):
        response = client.post(
            PNG_ENDPOINT,
            files={"file": ("figure.png", _png_bytes(), "image/png")},
            data={"dpi": "300"},
        )
        assert response.status_code in (401, 403)

    def test_nosniff_header(self, client, make_user, bearer):
        """回显用户内容必须带 nosniff，防止浏览器按内容猜类型。"""
        user = make_user(email="b511-i@imut.edu.cn")
        response = client.post(
            PNG_ENDPOINT,
            headers=bearer(user),
            files={"file": ("figure.png", _png_bytes(), "image/png")},
            data={"dpi": "300"},
        )
        assert response.headers.get("x-content-type-options") == "nosniff"
