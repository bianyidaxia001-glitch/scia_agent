# 组员 A 交付核查（在你自己 PowerShell 里跑）

> 我的沙箱环境连 GitHub 会卡在凭据管理器，所以下面的命令请在**你自己的 PowerShell** 里执行。
> 逐段粘贴，每段看输出再说下一段。

---

## 第 1 步：确认他到底推没推上去

```powershell
cd C:\Users\Huajixia-Li\Desktop\IMUFE_SR_Agent
git fetch origin --prune
git log --oneline origin/main..origin/dev-a
```

**判断标准：**

| 输出 | 含义 | 下一步 |
|---|---|---|
| 打印出一串提交 | 他推上来了 | 进第 2 步 |
| **什么都不打印** | **他没推上去**（提交只在他本地，或推送失败） | 让他重推，见文末 |
| 报错 `could not read Username` | 他自己那边推送没成功 | 让他重推 |

再补一条，看分支有没有落后：

```powershell
git rev-list --count origin/dev-a..origin/main
```

如果这个数字**大于 0**，说明他的 dev-a 还没合并 main，他可能是在旧代码上写的。

---

## 第 2 步：确认他改了哪些文件

```powershell
git diff --stat origin/main...origin/dev-a
```

`...`（三个点）表示「从两条分支的共同祖先算起，他这边改了什么」。

**应该看到这些文件**（A04-A07 的产出）：

| 任务 | 预期文件 |
|---|---|
| A04 翻译/总结/关键词 | `backend/app/services/translate.py`、`backend/app/api/v1/*.py`（新增路由）、`backend/app/schemas/*.py` |
| A05 处理面板 | `frontend/src/components/DocProcessPanel.vue`（应该是**修改**，不是新增） |
| A06 PDF→Word | `backend/app/services/pdf_to_docx.py` |
| A07 图表提取 | 与图表提取相关的 service / api |

**三个红旗：**

1. **`DocProcessPanel.vue` 显示为「新增文件」** → 他没用我给的占位版，而是自己新建了一个。
   这会导致两份文件并存，需要先处理再合并。
2. **`ReaderView.vue` 出现在列表里** → 他改了我在维护的文件，合并时会冲突。
   先看他改了什么，别急着合。
3. **出现 `.env` 或 `scia_demo.sqlite3`** → 他误提交了不该提交的东西，**必须拦下来**。

---

## 第 3 步：看代码有没有真东西

```powershell
git diff --stat origin/main...origin/dev-a | Select-String "insert|delete"
```

如果某个文件只是加了几行、还带着 `TODO` / `pass` / `NotImplemented`，说明是空壳。
可以逐个看：

```powershell
git show origin/dev-a:backend/app/services/translate.py
```

---

## 第 4 步：合并前先在他的分支上跑测试

**不要直接合进 main。** 先创建临时分支验证：

```powershell
git checkout -b merge-test origin/dev-a
cd backend
D:\WEIA\venvs\scia-backend\Scripts\python.exe -m pytest -q
```

如果 pytest 数量比基线 **837** 少，说明他删了测试；如果报错，看他改坏了什么。

再跑前端：

```powershell
cd ..\frontend
npm run type-check
npm run test
```

前端基线是 **149**。

---

## 第 5 步：确认没问题再合

```powershell
git checkout main
git merge --no-ff merge-test
```

用 `--no-ff` 是为了保留「这是一个功能分支合并」的记录，将来出问题好回滚。

合完再跑一次全量测试，确认没变少。

---

## 如果第 1 步显示「什么都没打印」

说明提交根本没到 GitHub。让他检查这几条：

```powershell
# 1. 他是不是真的提交了
git log --oneline -5

# 2. 他是不是在 dev-a 分支上
git branch --show-current

# 3. 他推的时候有没有报错
git push origin dev-a

# 4. 推送后确认远端真的有了
git ls-remote origin dev-a
```

第 4 条最关键：`git push` 显示成功**不等于**真的上去了，`ls-remote` 才能确认。
如果 `ls-remote` 输出的哈希和他本地 `git rev-parse HEAD` 一致，才算真推上去了。

---

## 一个容易被忽略的可能

他做 A05 时如果拿到的是**旧压缩包**（`IMUFE_SR_Agent_组员开工包.zip`，11M 那个），
那个包里**没有** `DocProcessPanel.vue`，他会以为要自己新建。

所以第 2 步如果看到 `DocProcessPanel.vue` 是「新增」，先问一句他用的哪个包，
再判断是他理解错了还是我给的包不对。
