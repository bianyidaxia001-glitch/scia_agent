# `_工作区/` — 内部工作文件

> **不进交付包**。这里是开发期用的探针、截图、语料与各轮重做的工作区。
> **接手时先读这一份**：它告诉你哪些能直接用、哪些只是留档。

整理于 2026-12-10（计划表 D4）。整理前 149 个文件平铺在根目录，分不清谁还能用。

---

## 一、四个分区，看名字就知道能不能用

| 目录 | 是什么 | 能跑吗 | 数量 |
|---|---|---|---:|
| **`_tool/`** | **可复用工具** | ✅ 能。这是你应该找的地方 | 68 |
| **`_probe/`** | 一次性历史脚本 | ⚠️ **不保证**。它们依赖当时的后端版本与数据状态 | 41 |
| **`_shots/`** | 截图产物 | — | 32 |
| 各轮重做的子目录 | 某一轮改造的完整工作区（含该轮的专用脚本与产物） | 视目录而定 | 10 |

**根目录只放目录，不放散落的脚本或图片。** 这条由 `_tool/_verify_layout.py` 守着，违反就红。

### 子目录清单

`UI重做_v2/`（v2 皮肤与审计）· `_布局重做/`（布局验收）· `_界面诊断/`（密度与主操作占比）·
`_UI细节排查/` · `_b37/` `_b39/` `_b310/` `_b313/`（B3 各批次）· `eval/`（RAG 评测）

> 这些目录里的脚本**留在原处不动**：它们只服务那一轮，且多用相对路径。
> 想知道某一轮做了什么，看目录里的 `方案.md` / 报告。

---

## 二、`_tool/` 按用途分（68 个）

### 后端巡检（4）—— 最常用，判据看 `code` 不看状态码

| 脚本 | 测什么 | 跑法 |
|---|---|---|
| `_smoke_all_get.py` | 78 条无参 GET | 需后端在跑 |
| `_smoke_param_get.py` | 61 条带参 GET，自动从库里取真实 id | 同上；`-v` 看明细，`--skips-md` 打印「本轮跳过」表 |
| `_smoke_write_path.py` | **101 条写端点越权**。两侧各打一次（自己的 id / 别人的 id），**在库副本上跑**（自起 8011 临时后端，跑完销毁） | 约 3 分钟；见 `docs/巡检_写路径_20261210.md` |
| `_smoke_pages.mjs` | 24 页能否渲染 | 需后端 + 前端在跑 |

### 样本与数据（4）—— 写新脚本时要真 id 就用这套

| 脚本 | 干什么 |
|---|---|
| `_samples.py` | `SampleBook`：按路径取样本。处理了四个坑：`sa.Uuid` 存无连字符 hex / 多参数必须层级一致（`fill`）/ 越权侧优先取最私有行 / 共享表没有"别人的"概念 |
| `_seed.py` | 反射建表补空表（给巡检副本造数据） |
| `_request_body.py` | 从 OpenAPI schema 造最小合法 body。**拒绝编假 uuid** —— 会混淆"无权"与"不存在" |
| `_selftest_samples.py` | 上面三个的自检（7 节，不依赖后端，2 秒） |

### 分区自检（1）

`_verify_layout.py` —— 三个分区在不在、`_tool/` 里每个脚本算出的仓库根对不对、根目录有没有散落文件。
**动了 `_工作区/` 的结构就跑它。**

### 验收探针（27）—— 按需跑，多数进 `check-all.bat`

功能验收：`_verify_control`（控件高度）· `_verify_empty`（空态/骨架）· `_verify_undo`（撤销）·
`_verify_focus` + `_mutate_focus`（真实按键与变异自检）· `_verify_search_paging` · `_verify_select_group` ·
`_verify_anchor_role` · `_verify_terms_copy` · `_verify_pipeline` · `_verify_mentor` · `_verify_dedup` ·
`_verify_global_search` · `_verify_rbac` · `_verify_b7` · `_verify_blocks` · `_verify_three`（骨架屏三处跳变）·
`_verify_optimistic` · `_verify_inline_error` · `_verify_jobfloat` · `_verify_layout2` · `_verify_review_fold` ·
`_verify_project`

PPT 专项：`_verify_ppt_entry` · `_verify_ppt_dialog_fit`（弹窗几何）· `_verify_ppt_e2e`（读回 pptx）

骨架屏：`_verify_skeleton` — **必须用 CDP `Fetch.requestPaused` 拦接口**，靠肉眼量不到（本机接口 30ms，骨架一闪而过）

### 浏览器与截图（10）

| 脚本 | 干什么 |
|---|---|
| `_browser.mjs` | CDP 启动器，**固定 mkdtemp profile**。别自己写 spawn —— 它会清理残留 profile 锁 |
| `_accounts.mjs` | 三端 token（admin / mentor / member），进程内缓存 |
| `_clean-edge-temp.mjs` | 清残留 profile（曾因 Temp 堆了 439 个目录导致 Edge 冷启动 40s，脚本被 SIGTERM 误判成"页面坏了"） |
| `_shot.py` / `_shot.mjs` / `_shot_el.mjs` / `_shot_detail.mjs` / `_shot_tab.py` / `_shot_activity.py` / `_v2_shot.mjs` | 各形态截图 |

### 审计与量测（9）

`_probe-body.js` —— **不是独立脚本**，是 `_walkthrough.mjs` 注入页面的那段 JS。
单独成文件是因为它内部注释里有反引号，放在模板字符串里会把字符串提前闭合
（报 `Unexpected identifier`，而且运行到第 128 行才发现）。**别删**，也别单独跑。


`_visual_audit2.mjs`（**遮挡检测**，`elementFromPoint` 采样）· `_layout_regress.mjs`（63 次加载判溢出）·
`_measure_page_wait.mjs`（21 页数据等待）· `_ui_health.mjs`（六类显示异常 + 控制台）·
`_ui_overlay.mjs`（弹层）· `_pager_zoom.mjs`（分页可见性）· `_fullaudit.mjs` · `_walkthrough.mjs`（12 个冷门功能走查）

### 素材与语料（10）

`_fetch_arxiv_samples.py` / `_fetch_arxiv_via_list.py`（**后者绕过 API 429**）· `_make_synthetic_scans.py` ·
`_check_samples.py` · `_import_samples.py` · `_probe_scale.py`（数据量放大到 2000/20000 篇）·
`_b81_rehearsal.py`（主线 8 步 API 预走查）· `_ontology_review.py`（学科本体审阅表）·
`_a6_probe.mjs`（生成类文案落点）· `_sync_paths.py`（**仓库改名后必跑**，校准 MCP 绝对路径）

### 交付打包（3）

`_打包交付.py` · `_打包给组员.py` · `_验证交付包.py`

> ⚠️ 这三个曾经必须"在 `_工作区/` 里运行"（`parent.parent` 按自己在子目录里算）。
> 2026-12-10 已改成**自愈找根**（向上找含 `backend/` + `frontend/` 的目录），
> 现在在哪个子目录跑都对。但**改完没有实跑验证**（会生成压缩包，不擅自产生）。
> 下次真要打包时，先用 `--dry-run` 之类看它数到的文件数对不对。

---

## 三、`_probe/` 是什么（41 个）

**历史留档，不保证能跑。** 典型内容：

- 某一批次的专项验证：`_b9_*.py`（学科本体泛化的 A/B 对比、零回归）、`_a3_edge3.mjs`、`_verify_a2.mjs`
- 用完的功能验收：`_verify_idea_patch.py`、`_verify_ppt_e2e.py` 等早期版本
- 调试残留：`_probe-body.js`、`_skin-D.css`、`_overflow_baseline.json`

它们的 `import` 已指向 `../_tool/_browser.mjs`（机械改过，能加载），
但**业务上能不能跑通取决于当时的后端版本与数据** —— 别指望。

**什么时候该删**：确认某个脚本对应的功能已被更好的工具替代、且半年没人碰过。
删之前先 `grep -rn "<脚本名>" ..` 看有没有文档引用。**不要整目录删。**

---

## 四、往后再加文件，守三条

1. **先想清楚是"工具"还是"一次性"**。工具进 `_tool/`，一次性的进 `_probe/`。
   拿不准就放 `_probe/` —— 误放进去的代价是"下次没人用"，误放 `_tool/` 的代价是"下次用了坏的"。
2. **工具头部写清用途与用法**（表格里的那一行不是装饰，是别人决定用不用的依据）。
3. **脚本自己找仓库根，不写死层级**：

   ```python
   ROOT = next(
       p for p in Path(__file__).resolve().parents
       if (p / "backend").is_dir() and (p / "frontend").is_dir()
   )
   ```

   `Path(__file__).parent.parent` 是 2026-12-10 之前全仓 25 个脚本的写法，
   移一层目录就会算错，而**它不报"路径错了"，只报"文件不存在"或静默查个空库**。

---

## 五、验证这份 README 没写错

```bash
# 分区结构 + 每个脚本的仓库根推导（不需要后端）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_verify_layout.py

# 样本工具自检（不需要后端）
D:/WEIA/venvs/scia-backend/Scripts/python.exe _工作区/_tool/_selftest_samples.py
```

两条都进 `check-all.bat` 的 probes 段。改了 `_工作区/` 的结构后跑它们。
