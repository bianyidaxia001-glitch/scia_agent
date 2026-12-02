# 布局重做（2026-12-02）

## 结论

「过多的小窗口、不知道该点哪个」是可测量的问题：一屏里的**有边界容器数**与**平铺控件数**。
诊断后只重做了真正乱的 6–8 个页面，其余页面的问题只是「没有标题」。

## 三个工具

| 文件 | 用途 |
|---|---|
| `_structure.mjs` | 结构诊断：横贯条 / 有边界容器 / 可点控件 / 多控件行 |
| `_verify.mjs` | 验收：h1 是否存在 / 边框数 / 整页溢出 / 轴是否生效 |
| `_shot2.mjs` | 批量截图（固定 profile，不再堆 Temp） |
| `_probe-tall.mjs` | 单页逐块量高度，找把页面顶长的那一块 |

用法：

```bash
TOK=$(curl -s --noproxy '*' -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@imut.edu.cn","password":"Scia2026demo"}' \
  | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

node _verify.mjs "$TOK" library papers figures reviews feedback
node _shot2.mjs "$TOK" final library papers figures
```

**注意**：`_shot2.mjs` 的 profile 固定在 `%TEMP%/edge-verify-fixed`。
早先每个探针自建一个 `edge-*` 目录且从不清理，Temp 里堆到 439 个，
Edge 冷启动从 2s 退化到 40s+，脚本被 SIGTERM，看起来像「页面坏了」。

## 改造前 → 改造后

| 页面 | 横条 | 容器 | 控件 | 改法与结果 |
|---|---|---|---|---|
| 文献库 | 14 | 30 | 34 | 轴 + 一行面 → 容器 1，控件 12 |
| 论文撰写 | 4 | 39 | 86 | 章节树进轴、引用池折叠 → 控件约 30，正文 +168px |
| 科研绘图 | 4 | 24 | 98 | 三行工具 → 一行 + 画布竖轨 + 底部条 → 控件约 20 |
| 综述 | 51 | 54 | 45 | 折叠头 ×2 + 长表限高 → 溢出 1384 → 317 |
| 反馈 | 83 | 102 | 43 | 折叠头 ×4 + 长表限高 → 溢出 3658 → 694 |
| 其余 14 页 | — | — | — | layout 层兜底页头（13 页原先无 h1） |

## 最终验收

- 18 页全部有 h1
- 16 页整页不溢出；`/reviews` 317、`/feedback` 694（已登记为例外，见 `docs/design-v2.md` §4.3）
- 三道样式校验全绿，字号 525/525 = 100%
- 类型检查通过，前端测试 679 条 / 43 文件全过

## 规格

写在 `docs/design-v2.md` §4.3（页面结构：轴—面），含 ASCII 骨架图与三条硬规则。
