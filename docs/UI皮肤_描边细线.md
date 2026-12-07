# UI 皮肤：描边细线（D 方向）

> **状态**：三项待定已确认（Q1 编号下线 / Q2 页底 `#f5f7fa` / Q3 顶栏同白），可开工。
> **规模**：11 人日，6 阶段。只动视觉层，布局与功能一行不改。
> **更新**：2026-12-07

---

## 一、取值总表（执行时照抄）

### 1.1 面与线

| v2 token | 现值 | D 值 | 引用量 |
|---|---|---|---:|
| `--paper-1` 页面底 | `#f7f7f4` | `#f5f7fa` | 32 |
| `--paper-0` 内容面 | `#ffffff` | `#ffffff`（不变） | — |
| `--paper-card` 卡片 | `#fffefb` | `#ffffff` | 6 |
| `--paper-2` 选中底 | `#efefea` | `#f7f9fb` | — |
| `--rule` 线 | `#e2e2dc` | `#dde3ea` | 多处 |
| `--rule-warm` 卡片描边 | `rgba(120,105,80,.1)` | `#dde3ea`（与 `--rule` 同值） | — |
| `--table-head-bg` | `transparent` | `#ffffff` | 新增 |
| `--table-line` 行分隔 | `var(--rule)` | `#e9edf2` | 新增 |

### 1.2 字

| v2 token | 现值 | D 值 | 引用量 |
|---|---|---|---:|
| `--ink-900` | `#16181d` | `#101828` | 269 |
| `--ink-600` | `#3d434b` | `#4a5568` | — |
| `--ink-400` | `#6b7178` | **`#6b7178` 不动**（见 §3.1） | 177 |
| `h1` 字体族 | `--ff-serif` 宋体 | `--ff-sans` 黑体 | 1 |
| `h1` 字距 | `.2px` | `-0.2px` | 1 |

### 1.3 主色与语义

| 变量 | 值 | 说明 |
|---|---|---|
| `--primary` | `#2563eb` | 主色 |
| `--primary-hover` | `#1d4ed8` | hover / 按下 / focus 环 |
| `--primary-soft` | `#f2f7ff` | 侧栏选中底、选中行底 |
| `--primary-line` | `rgba(37,99,235,.4)` | 选中卡描边 |
| `--ok` | `#15803d` | 成功 |
| `--ok-soft` | `#f0fdf4` | 成功标签底 |
| `--danger` | `#b91c1c` | 危险 / 删除 |
| `--danger-soft` | `#fef2f2` | 危险标签底 |

### 1.4 圆角 / 阴影 / 尺寸

| 变量 | 值 | 用途 |
|---|---|---|
| `--r-card` | `6px` | `.page-card`、`.panel` |
| `--r-box` | `6px` | 按钮、输入框、下拉、弹层、tab |
| `--r-tag` | `4px` | 标签、chip、徽章 |
| `--r-pill` | `999px` | 进度条、头像、圆点 |
| `--r-flat` | `0` | **永远直角**：td/th、行分隔、块内元素 |
| `--shadow-card` | `none` | 卡片零阴影 |
| `--shadow-pop` | `0 10px 28px -12px rgba(16,24,40,.14), 0 0 0 1px #c2ccd8` | **弹层必须保留**（§3.3） |
| `--row-h` | `50px` | 表格行高（现值 44 是死 token，§4.2） |
| `--pad-card` | `16px` | 卡片内距（现 20） |
| `--nav-bg` | `#ffffff` | 侧栏 + 顶栏 |
| `--nav-marker` | `2px` | 导航当前项竖标 |

---

## 二、开工前必须知道的三个技术事实

### 2.1 样式加载顺序 —— 皮肤层只能放最后

```
main.css → tokens.css → legacy-bridge.css → layout.css → axis.css
```

`legacy-bridge.css` 在 `tokens.css` **之后**，且里面把 `--scia-primary` 重新指向了 `--ink-900`。

**结论**：新建的 `styles/skin/blue.css` 必须 import 在 `axis.css` **之后**，
否则所有 `--scia-*` 改动会被 bridge 盖回去，表现为「改了没反应」。

```ts
// main.ts
import "./styles/v2/axis.css";
import "./styles/skin/blue.css";   // ← 必须最后
```

### 2.2 `legacy-bridge.css` 里 61 处把颜色压平了 —— 这才是 S1 的真正工作量

v2 为了消灭「彩色小方块」，在 bridge 里做了一整套压缩映射：

| 压制方式 | 处数 | 例子 |
|---|---:|---|
| 直接 `transparent` | 12 | `--scia-tone-blue-bg: transparent`、`--scia-primary-halo: transparent` |
| 指向 `--ink-*` | 26 | `--scia-tone-green-fg: var(--ink-600)` |
| 指向 `--paper-*` | 23 | `--scia-primary-soft: var(--paper-1)` |

**这解释了为什么「改 `--scia-primary` 一处就全站变蓝」只对了一半**：
`--scia-primary` 本身能变，但 `--scia-tone-*` 五家族、`--scia-primary-soft`、
`--scia-primary-a08/a10/a35` 这些**衍生态**仍是透明的。不重写这 61 行，
表格里的状态标签、浅蓝底、光晕全都不会回来。

**S1 的口径**：不是「改 13 个值」，是「改 13 个值 + 重写 61 条压平映射」。

### 2.3 Element Plus 的派生色是硬编码旧蓝，与主色脱节

`main.css:284` 段现状：

```css
--el-color-primary: var(--scia-primary);      /* 跟随主色 ✓ */
--el-color-primary-dark-2: var(--scia-primary-dark);
--el-color-primary-light-3: #5a83f0;          /* ✗ 硬编码，永远是蓝 */
--el-color-primary-light-5: #92b1f5;          /* ✗ */
--el-color-primary-light-7: #c4d4f9;          /* ✗ */
--el-color-primary-light-8: #d9e3fb;          /* ✗ */
--el-color-primary-light-9: #ecf1fd;          /* ✗ */
```

v2 时代主色是墨黑，这五个浅蓝变体一直没跟着改（既有缺陷）。
换成 D 之后主色回到蓝，`light-3/5/7/8/9` 必须**按 `#2563eb` 重算**，否则
EP 的 hover / disabled / 浅底会是一套和主色不匹配的蓝。

同时 EP 圆角在 `legacy-bridge.css:241-243` 被指向 `var(--r-0)`：
`--el-border-radius-base` / `-small` / `-round` 三行要改成 `--r-box` / `--r-tag` / `--r-pill`。

---

## 三、三条实测结论（已用对比度计算验证）

### 3.1 `--ink-400` 不能跟着 mockup 改成 `#7b8697`

| 前景 | 卡片白 | 页底 `#f5f7fa` | 判定 |
|---|---:|---:|---|
| `#7b8697`（mockup 值） | 3.68 | 3.56 | ✗ 不达 AA |
| `#6b7178`（v2 现值） | **4.93** | 4.76 | ✓ |

`--ink-400` 承载表头、单位、年份、编号，是要读的字。**保留 `#6b7178`**，
这是 D 唯一偏离 mockup 的地方。

### 3.2 卡片与页底只差 1.09:1，全靠描边 1.29:1 分层

| 对比 | 比值 |
|---|---:|
| 卡片 `#ffffff` vs 页底 `#fafbfc`（mockup 原值） | 1.03 |
| 卡片 `#ffffff` vs 页底 `#f5f7fa`（已定） | **1.09** |
| 描边 `#dde3ea` vs 卡片白 | 1.29 |
| 行分隔 `#e9edf2` vs 卡片白 | 1.18 ✓ 比描边更淡，正确 |
| 强调描边 `#c2ccd8` vs 卡片白 | 1.63 |

无阴影 + 1.03:1 会让卡片在投影仪上消失。已定 `#f5f7fa`。
**验收判据：两张截图并排，「一眼数得出几块卡片」。数不出来即不通过。**

### 3.3 `--shadow-card: none` 不能连弹层一起清

卡片零阴影，但 `--shadow-pop` 必须保留。无阴影的弹层会和背景糊成一片，
用户不知道自己在操作哪一层。

---

## 四、六处结构性改动

### 4.1 圆角语义分流（208 处 `var(--r-0)`）

v2 只有 0 与 3px 两档，208 处统一写 `var(--r-0)`，它同时表示「容器该圆」和
「这里本就该直」。直接改值会让表格单元格、行分隔、进度条全变圆。

**两步走，不可合并**：

| 步 | 动作 | 验证 |
|---|---|---|
| ① 分流 | 按 §1.4 的五个语义新增 token（初始全 0），把 208 处 `var(--r-0)` 归类改过去 | 截图与改造前**逐像素一致** |
| ② 赋值 | 给 `--r-card/box/tag/pill` 赋 6/6/4/999 | 表格 td 的 `border-radius` 仍为 `0px` |

分流判据：

| 位置 | 归到 |
|---|---|
| `.el-button` / `.el-input` / `.el-select` / `.el-dialog` / `.el-tabs` | `--r-box` |
| `.page-card` / `.panel` / `.card` | `--r-card` |
| `.el-tag` / `.chip` / `.badge` | `--r-tag` |
| `td` / `th` / `tr` / `hr` / 伪元素细线 | `--r-flat` |
| 不确定 | `--r-flat`（保守，直角不会错） |

### 4.2 `.page-card` 从「区块」变回「卡片」

**范围**：28 处 / 11 文件 / 6 页。这是唯一与已完成工作冲突的地方。

`layout.css:464–575` 那套机制分三步拆：

| 步 | 动作 |
|---|---|
| ① 删编号 | 删 `.page-card::before`（`counter(block)`）、`::after`（1/3 短墨线）、`counter-reset: block` 两条、`counter-increment: block` |
| ② 反转样式 | `border: 0 !important` → `1px solid var(--rule)`；`background: transparent` → `var(--paper-0)`；`border-radius: 0` → `var(--r-card)`；`box-shadow: none !important` **保留** |
| ③ 改间距 | `padding-top: 23px` → `var(--pad-card)` 16px；块间 `margin-top: 24` → `16` |

**注意**：选择器保持现有的 `.layout .el-card.page-card`(0,3,0) 不降级，
它要压住下面那条 `.layout .el-card`(0,2,0) + `!important`。

**代价**：推翻 B2-2 / B1-6 的设计语言。那两项是为「无边界区块」服务的
（当时的问题是「一屏 4–6 个边框，每个都在说我是独立的东西」）；换成白底描边卡片后，
边界重新成为分层手段，编号就多余了。**计划表里 B2-2 / B1-6 的完成状态不改。**

### 4.3 标签从「只有字色」变回「浅底方块」

`layout.css:1035–1080` 段现在是「无底、无框、无内距，只有字色」。

改为：`background: var(--ok-soft)` / `var(--danger-soft)` + `border-radius: var(--r-tag)` + `padding: 0 4px`。

三条不能破：

- 颜色只用 `--ok` / `--danger` / `--ink-600`（紫橙不恢复）
- 表头内的标签不加底（表头本身有底色）
- 逐行标记的标签不加底（一列彩色小方块正是 v2 要消灭的）

### 4.4 `--seal` 的 72 处按语义分流

`--seal #b23a28` 现在同时承担「危险」与「强调」。D 有两个色，必须分开。

| 上下文 | 约数 | 改成 |
|---|---:|---|
| 删除按钮、删除确认、错误提示 | 30 | `--danger` |
| `--seal-soft` 报错条底 | — | `--danger-soft` |
| 导航当前项竖标 | 1 | `--primary`，2px |
| 选中标记、强调数字、当前项 | 20 | `--primary` |
| `--mark-yellow/green/blue/pink/gray` 标注色 | 5 组 | **不动**（用户存的标注数据，换皮肤不改历史） |

### 4.5 标题去衬线

`.scia-v2 h1, .scia-v2 .u-serif` 现在走 `--ff-serif`。
改成 `--ff-sans`，`letter-spacing` 从 `.2px` 改 `-0.2px`。

不动 `--ff-serif` 变量本身（其他地方可能引用）。
改完 `grep -rn "u-serif"` 确认无遗漏。

### 4.6 顶栏与侧栏统一白

顶栏底改 `var(--paper-0)`，与侧栏同色形成 L 形白框；
底边加 `1px solid var(--rule)` 与内容区分开（没有阴影必须靠线）。

改之前先确认顶栏原来有没有 `border-bottom`：有则保留，没有则新加，
否则白顶栏与白卡片会连成一片。

---

## 五、阶段与文件清单

| 阶段 | 人日 | 改哪些文件 | 交付 | 状态 |
|---|---:|---|---|---|
| **S0** | 1 | `main.ts`（加一行 import）<br>新建 `styles/skin/blue.css`、`skin-rules.json`<br>`scripts/verify-radius.mjs`、`scripts/verify-color.mjs`、`_工作区/UI重做_v2/_audit.mjs` | 皮肤层骨架；双口径闸门；`data-skin` 开关 | ✅ 12-07 |
| **S1** | 2.5 | `styles/skin/blue.css`（主战场）<br>`styles/main.css`（EP 派生色重算）<br>`styles/v2/legacy-bridge.css`（61 条压平映射） | 全站变蓝；语义色就位；`--seal` 分流完 | ✅ 12-07 |
| **S3** | 2.5 | `styles/v2/layout.css`（464–575 / 969 / 1035–1080 / 1188 四处）<br>`layouts/DefaultLayout.vue`（导航竖标） | 卡片变回卡片；标签方块化；表头白底；顶栏白 | ✅ 12-07 |
| **S2** | 3.5 → 0.5 | 全站 208 处 `var(--r-0)`（约 40 个文件） | 分流 → 赋值；表格仍直角 | ✅ 12-07（见 §11.1） |
| **S4a** | 0.5 | `styles/v2/tokens.css`（`h1` 两条选择器） | 标题黑体 + 负字距 | ✅ 12-07 |
| **S5** | 1 | 全站走查、截图存档、`AGENTS.md`、本文件 | 24 页 × 2 档；`_audit` 0 违规 | ✅ 12-07 |
| **合计** | **11 → 8** | | | |

**执行顺序：S0 → S1 → S3 → S2 → S4a → S5**

S3 提到 S2 前面的理由：D 的辨识度 80% 来自「描边卡片 + 蓝主色」，圆角只是精修。
S0/S1/S3 做完（约 6 天）就能拿到一个「已经是 D 了」的版本给甲方看；
圆角分流放后面，即使拖期也不影响观感判断。

---

## 六、闸门改造（S0）

**硬要求：不删任何一条规则，只加双口径。**

| 脚本 | 改动 |
|---|---|
| `verify:radius` | 允许集从 `skin-rules.json` 读，不再写死 |
| `verify:color` | 不改（仍禁止组件里写 hex） |
| `verify:fontsize` | 不改（字号不动） |
| `_audit.mjs` | 加主色系放行（`#2563eb` `#1d4ed8` `#f2f7ff`），其他饱和色仍判违规 |
| `_layout-check.mjs` | 不改（判 `scrollHeight > clientHeight`） |

```json
// frontend/scripts/skin-rules.json
{
  "paper": { "radius": [0, "50%", 999, 4], "auditSaturatedAllowed": [] },
  "blue":  { "radius": [0, 6, 4, 999, "50%"], "auditSaturatedAllowed": ["#2563eb", "#1d4ed8", "#f2f7ff"] }
}
```

脚本读 `process.env.SKIN || "blue"`。

---

## 七、验收口径

| 阶段 | 判据 | 怎么测 |
|---|---|---|
| **S0** | 两套口径都跑绿；`data-skin` 切换后**零像素变化** | `SKIN=paper npm run verify:radius` + `SKIN=blue ...`；截图 diff |
| **S1** | `--scia-primary` = `rgb(37,99,235)`；主按钮底色同值；`--tone-*-fg` 不再是墨灰；`--seal` 残留 = 0 | CDP 探针 + `grep -rn "var(--seal"` |
| **S3** | ① 卡片 `box-shadow` = `none`、`border-width` = `1px`、`border-radius` = `6px`<br>② 弹层 `box-shadow` ≠ `none`<br>③ 表头 `background-color` = `rgb(255,255,255)`<br>④ 顶栏与侧栏同为白<br>⑤ **「一眼数得出几块卡片」人工过** | CDP 探针 + 人工看图 |
| **S2** | 分流后逐像素一致；赋值后 `td` 的 `border-radius` 仍 `0px` | 截图 diff + `getComputedStyle` |
| **S4a** | `h1` 的 `font-family` 不含 `serif`；`letter-spacing` = `-0.2px` | `getComputedStyle` |
| **S5** | `_audit` 0 违规；`_layout-check` 两档无溢出；`npm run build` 通过；26 页截图存档 | 全套 |

**每阶段必跑**（不只 S5）：

```bash
cd frontend
npm run type-check && npm run build
npm run verify:radius && npm run verify:color && npm run verify:fontsize
cd ../_工作区/UI重做_v2 && node _audit.mjs "$TOKEN" && node _layout-check.mjs "$TOKEN"
```

**溢出是唯一可能被打破的基线**：字号不动（A3 已定），但 S3 把卡片内距 20→16、
块距 24→16 会改变高度。溢出超基线就回退该页间距，不要动字号去凑。

---

## 八、风险登记

| # | 风险 | 概率 | 影响 | 对策 |
|---|---|---|---|---|
| 1 | 皮肤层 import 位置错（放在 `axis.css` 之前）→ 改动被 bridge 覆盖 | 中 | **高** | §2.1；S0 第一件事就是验证「改 `--paper-1` 后页面底真的变了」 |
| 2 | 只改 `tokens.css`，忘了 `legacy-bridge.css` 的 61 条压平映射 → 标签/浅蓝底不回来 | **高** | 高 | S1 口径改为「13 值 + 61 映射」；验收加 `--tone-*-fg` 检查 |
| 3 | `.page-card` 反转踩 `!important` 特异性 | 中 | 中 | 沿用 `.layout .el-card.page-card`(0,3,0)，不降级 |
| 4 | 圆角分流分错，表格被弄圆 | 中 | 高 | 先分流跑截图 diff；不确定的归 `--r-flat` |
| 5 | 闸门没改先改样式 → 第一天全红 → 转头去改工具 | 中 | **高** | S0 放第一步；「不删规则」写死 |
| 6 | 卡片内距与块距变化让 26 页高度变化 → 溢出 | 中 | 中 | 每阶段跑 `_layout-check`；超基线回退该页间距 |
| 7 | 甲方看到第一版说「还是不够像旧版」 | 中 | 中 | S3 做完（约第 6 天）先给他看，不等 11 天 |

---

## 九、旧版（`4815b39`）的 13 处瑕疵 —— S3 时别重犯

旧版是参照物，不是标准。下表是它做得不够好的地方，D 已逐条吸收。

| # | 项 | 旧版状况 | D 的处理 |
|---|---|---|---|
| 1 | 卡片与内层不同心 | 卡片 12px 配内层 8px，内距 16 本应内层 0 | 卡片与容器统一 6px，内层不设圆角（天然同心） |
| 2 | 标签像胶囊 | 6px 配 11px 小字 | 改 4px |
| 3 | 行高太松 | 学生端 56px，一屏只看 8 行 | 50px |
| 4 | 蓝光晕像遗留 | 只用在 1 处 | 不用（卡片零阴影） |
| 5 | 语义色偏艳 | 绿 `#16a34a` / 紫 `#7c3aed` / 橙 `#d97706` | 只留绿红，且降深（`#15803d` / `#b91c1c`） |
| 6 | 表头底与页底几乎同色 | `#f7f8fa` vs `#f5f6f8`，差 2 阶 | 表头纯白，靠 `--table-line` 分隔 |
| 7 | 边框半透明不稳定 | `rgba(16,24,40,.08)` 在白/灰底深浅不一 | 实色 `#dde3ea` |
| 8 | 滚动条 | 有自定义两档，v2 丢了（Windows 是系统粗条） | S3 顺带恢复 |
| 9 | 焦点环看不清 | 蓝焦点环画在蓝按钮上 | `--primary-hover #1d4ed8` + 2px 外扩 |
| 10 | 三端密度 | 56 / 50 / 46 | 只做学生端 50，另两端保持现值 |
| 11 | `--row-h` 死 token | v2 定义了没人引用 | S1 接通（44 → 50，让表格真的用它） |
| 12 | 墨底按钮 | v2 主按钮是墨黑 | 蓝底白字 + hover `#1d4ed8` |
| 13 | 印章红当强调 | v2 导航竖标用 `--seal` | 改主色蓝 |

**旧版没有、D 要新建的两页**：拼图页 `CompositeView`、我的图库 `FigureLibraryView`。
同一套 token，不需特殊处理。

---

## 十、不做

| 不做 | 原因 |
|---|---|
| 字号阶梯 | 改它会破 26 页溢出预算，单独排期 |
| 布局（菜单分组、页面栅格、轴-面骨架） | 只换皮肤 |
| 紫 / 橙语义色 | 只恢复绿红 |
| 标注色 `--mark-*` | 用户数据，换皮肤不改历史标注 |
| 图表配色（ECharts 主题） | 不在皮肤层，另开一项 |
| 深色模式 | 从没做过 |
| 页面重排 / 组件重构 | 一行不动 |

---

## 十之二、预览实测（2026-12-07 17:20，真实页面注入 CSS）

在**真实产品**上注入 8.7 KB CSS 后截图（不是重画 mockup），6 页 × 前后各一张。
产物：`_工作区/UI皮肤探索/_真前-*.png` / `_真后-*.png` / `_D对比-*.png` / `_skin-D.css`。

### 注入后实测（`getComputedStyle`）

| 元素 | 期望 | 实测 | |
|---|---|---|---|
| 页面底 | `#f5f7fa` | `rgb(245,247,250)` | ✓ |
| 顶栏 / 侧栏 | `#ffffff` | `rgb(255,255,255)` | ✓ |
| 卡片 | 白底 + 1px 描边 + 6px + 无阴影 | `rgb(255,255,255)` / `1px rgb(221,227,234)` / `6px` / `none` | ✓ |
| 主按钮 | `#2563eb` | `rgb(37,99,235)` | ✓ |
| 标签 | 浅底 + 4px | `rgb(240,253,244)` / `4px` | ✓ |
| `h1` 字体 | 黑体 | `Source Han Sans SC`（原 `Source Han Serif SC`） | ✓ |

### 三个必须写进 S3 的新发现

**① 01/02/03 编号有「三处独立实现」，漏一处就残留**

| # | 位置 | 选择器 |
|---|---|---|
| ① | `components/StatCard.vue:123` | `.stat-card__no::before { content: counter(block) }` |
| ② | `styles/v2/layout.css:555` | `.page-card::before` |
| ③ | `views/home-view.css:147` | `.workspace > .workspace__card::before` |

第一版只改了 ②，结果「卡片改好了，但 KPI 上面还顶着 01 02 03」。
**S3 必须三处一起删**，并把 `counter-increment: block` 与 `.stat-card__rule`（编号右侧那条短线）一并下线。

**② 压住卡片的不是 `layout.css`，是 scoped style（特异性 (0,4,0)）**

`views/home-view.css:122`：

```css
.layout .el-card.workspace__card[data-v-820d8d61], body .el-card.workspace__card[data-v-...] {
  border: 0 !important; background: transparent !important; box-shadow: none !important;
}
```

Vue scoped 的 `[data-v-xxx]` **额外算一个类级别**，把特异性从 (0,3,0) 抬到 **(0,4,0)**。
阶梯实测：`.el-card`(0,1,0) ✗ → `.layout .el-card`(0,2,0) ✗ → 加 `.workspace__card`(0,3,0) ✗ → 加两个 `[class]`(0,4,1) ✓。

**真实实施时改源文件**（删掉那三行 `!important`），不需要任何 hack ——
但**要知道它在 scoped style 里**，否则会去 `layout.css` 里白找。

**③ 绘图页左栏表格本来就被截断 —— 不是 D 引起的**

`_真前-06`（未注入）就有 `票据市场统一…`、列宽不足、数值挤在一起。
注入前后 `panel` 宽 300 / `scrollHeight` 569 **完全一致**，说明 D 没有加剧它。

这是 v2 的既有缺陷（左栏 300px 放 5 列）。**不在本轮范围**，但 S5 走查时会看到，
不要误判成「换皮肤换坏了」。要修需另开一项（把固定列改成按内容分配）。

---

## 十一、执行实测（2026-12-07 收口）

### 11.1 五处计划被实测推翻

| 计划里写的 | 实测 |
|---|---|
| S2 要改 208 处 `var(--r-0)`，3.5 人日 | **234 / 252 个零圆角规则块是块内小元素，本来就该直角**。`--r-card` 一处改值已覆盖全部容器 → **0.5 人日** |
| 全站 26 页 | layout 内是 **24 个业务路由页**。三处要更正：① 原清单照「11 项业务菜单」抄，漏了 `/topics`（科研选题，在侧栏「构思」组）；② `/schematic` 是 `redirect` 到 `/figures?tab=schematic`，不是独立页，但它是**不同的页签状态**（md5 与 `/figures` 不同），所以仍拍一张；③ 加 login / register / forbidden 三个无 layout 页 = **28 张截图 × 2 档** |
| 圆角 `!important` 只在 `PaperPreview.vue` | 皮肤层要压 v2 的 `!important`，`blue.css` 里另有 8 处。这是「换皮肤」的必要动作，不是补圆角的捷径 |
| `--scia-tone-amber-*` 应映射成红（amber=「要你看」） | **错**。amber 有 65 处引用，绝大多数是**说明性提示**（阅读器「这篇原文是中文」、导出说明）。改回琥珀 `#fffbeb` / `#b45309` |
| 走查清单 = 全部页面 | 清单是从「11 项业务菜单」抄的，两个错：**漏了 `/topics`**；**把 `/schematic` 当成独立页**（它 `redirect` 到 `/figures?tab=schematic`，但页签状态不同，仍要拍）。**用「侧栏菜单」推页面清单必然漏** —— 应该读 `router/index.ts` 的 `path` 列表，去掉 `public` 与 `redirect` |

### 11.2 计划里没写、但必须做的两件

**① `--rule-strong` 从墨黑改灰**

25 处 `border: ... var(--rule-strong)` 都是墨黑（16:1）。白卡 + 冷灰底之后，
一条 668px 的实线成了页面上最重的东西，比卡片边框（1.29:1）重 12 倍。
改 `#c2ccd8`（1.63:1）。**计划 C4 提过，但没写具体值，也没提这是 25 处。**

**② 禁用按钮从「淡品牌蓝」改中性灰**

`#a8c2f5` + 白字 = **对比度 1.9:1**，`/search` 的「导入文献库 (0)」白字几乎读不出来
（审计 `sat=0.31` 报出）。

更根本的是语义：淡蓝读起来像「次级可用按钮」，而不是「现在不能按」。
**蓝色只能表达一件事 —— 可以点。** 禁用态退出色相，走灰阶（`#eef1f6` + `#8f9aaa`）。

### 11.3 收口数值

| 项 | 结果 |
|---|---|
| `_audit`（24 页） | **0 违规** |
| `verify:radius` blue / paper | 双口径均通过（paper 扫 91 文件 / 476 token） |
| `verify:color` / `fontsize` / `pagehead` | 通过（硬编码 0 处、字号 100% 两档、页头 0 处手写） |
| `npm run build` | 通过 |
| 两档截图 | `docs/_截图_v2存档/{1440,1280}/` 各 28 张 |
| 溢出（`_layout-check` 两档） | 21 页 0；`/reviews` `/feedback` `/topics` 允许页内滚动；`/briefs` 已知未解决 |

`/topics` 是 A 档（`AGENTS.md` §10.1 已判），**整页溢出是它被允许的行为**，
但当前它与内部的 `.topic-view__list-body` 形成了**双层滚动** ——
与 A 档「单层滚动」的口径不一致，记为待办（重新分配「表单 / 方案区 / 引导条」三块的高度）。

---

## 十二、开工前检查

- [x] Q1 / Q2 / Q3 已确认（编号下线 / 页底 `#f5f7fa` / 顶栏同白）
- [ ] 未提交改动先处理（B5-21/22 与打包脚本，`git status` 有 100+ 项）
- [x] 后端 8000 在跑，`data/scia_demo.sqlite3` 可读
- [x] `_工作区/_uiold`（旧版 worktree）与 5174 预览保留，随时对照
- [x] 现状截图存档（24 业务页 + `/schematic` 变体 + 3 无 layout 页 = 28 张 × 2 档 → `docs/_截图_v2存档/`）
- [x] `_工作区/UI皮肤探索/_mockups.html` 留作参照（D 的原始取值在里面）
