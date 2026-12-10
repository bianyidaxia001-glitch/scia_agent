"""端到端：模板 + 主题 + 嵌图三件事一起走真实接口，读回 pptx 验。

为什么不在浏览器里验：pptx 是下载流，浏览器断言只能验「点了有反应」，
验不了「文件里真有 6 节 / 真有深色底 / 真嵌了图」。这两层要分开测。
"""
import io
import urllib.parse
import httpx
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

BASE = "http://127.0.0.1:8000/api/v1"
c = httpx.Client(trust_env=False, timeout=180)

tok = c.post(f"{BASE}/auth/login", json={"email": "member-a@imut.edu.cn", "password": "Scia-A-2026"}).json()["access_token"]
H = {"Authorization": f"Bearer {tok}"}
ok = 0
total = 0

# 1) 造一张图进图库（真 PNG，走上传接口）
buf = io.BytesIO()
Image.new("RGB", (800, 500), (120, 160, 220)).save(buf, format="PNG")
apng = buf.getvalue()
r = c.post(
    f"{BASE}/figures",
    headers=H,
    files={"file": ("e2e.png", apng, "image/png")},
    data={"title": "E2E 测试图", "source": "chart", "width": "800", "height": "500", "dpi": "300"},
)
assert r.status_code in (200, 201), r.text[:300]
fig_id = r.json()["id"]
print(f"图库记录已建 {fig_id[:8]}")

# 2) 空大纲 + 模板 proposal + 深色主题 → 6 节骨架
r = c.post(
    f"{BASE}/achievements/ppt/outline",
    headers=H,
    json={"title": "E2E 模板", "outline": "", "template": "proposal", "theme": "dark"},
)
total += 1
assert r.status_code == 200, r.text[:300]
prs = Presentation(io.BytesIO(r.content))
n_slides = len(prs.slides)
# 骨架 6 节 + 封面 + 目录 = 8 页左右
good = n_slides >= 7
print(f"[{'PASS' if good else 'FAIL'}] 模板生成骨架 — {n_slides} 页（6 节 + 封面 + 目录）")
ok += good

# 深色主题：找出出现最多的填充色，应含 16181D
from collections import Counter
colors = Counter()
for slide in prs.slides:
    for sh in slide.shapes:
        try:
            if sh.fill and sh.fill.type is not None:
                rgb = str(sh.fill.fore_color.rgb)
                colors[rgb] += 1
        except Exception:
            pass
top = colors.most_common(3)
total += 1
good = any("16181D" in c0 or "16181d" in c0.lower() for c0, _ in top) or any(
    "16181d" in c0.lower() for c0 in colors
)
print(f"[{'PASS' if good else 'FAIL'}] 深色主题生效 — 出现最多的填充色 {top}")
ok += good

# 3) 有「图1」条目 + 传图 → 嵌图 1 张
outline = "# 主要结果\n- 图1 孔隙率随激光功率的变化\n- 一句补充说明"
r = c.post(
    f"{BASE}/achievements/ppt/outline",
    headers=H,
    json={"title": "E2E 嵌图", "outline": outline, "figures": [fig_id]},
)
total += 1
assert r.status_code == 200, r.text[:300]
prs2 = Presentation(io.BytesIO(r.content))
pics = [s for sl in prs2.slides for s in sl.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
good = len(pics) == 1
print(f"[{'PASS' if good else 'FAIL'}] 图库 id 嵌图 — PICTURE {len(pics)} 张")
ok += good

# 4) 灰度截断：故意传一个不存在的图 id → 200 + 提示，不失败
r = c.post(
    f"{BASE}/achievements/ppt/outline",
    headers=H,
    json={"title": "E2E 缺图", "outline": outline, "figures": ["00000000-0000-4000-8000-000000000000"]},
)
total += 1
hint = urllib.parse.unquote(r.headers.get("X-Ppt-Hints", ""))
good = r.status_code == 200 and "不在你的图库" in hint
print(f"[{'PASS' if good else 'FAIL'}] 缺图只跳过不失败 — HTTP {r.status_code} / hint={hint[:60]}")
ok += good

# 5) 清理：删掉这张图
c.delete(f"{BASE}/figures/{fig_id}", headers=H)

print(f"\n{ok}/{total} 通过")
raise SystemExit(0 if ok == total else 1)
