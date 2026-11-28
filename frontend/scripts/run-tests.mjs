#!/usr/bin/env node
/**
 * 跑前端单元测试，把「用例真的失败」和「vitest 在 Windows 上的临时文件缺陷」分开。
 *
 * ## 为什么需要这个包装（2026-11-28）
 *
 * `npm run test` 偶发红（实测 6 次里 1 次），但用例本身全过，退出码却是 1，
 * 原因是 vitest 自己报了 1 个 unhandled error：
 *
 *     Error: EPERM: operation not permitted, open
 *       'C:\Users\...\Temp\<随机>\web\40b9f1f37d5bd759c353e90078138580f67eb091'
 *      ❯ Proxy.fetch .../vitest/dist/chunks/resolveConfig.rBxzbVsl.js:6643:7
 *
 * ## 根因（已实测确认，不是猜的）
 *
 * vitest 把转换后的模块代码落盘给 worker 读，路径是
 * `os.tmpdir()/<projectId>/<transformMode>/<sha1(模块id)>`。它对**同一进程内**的
 * 重复 fetch 用 Map 去重了，但**跨进程不去重** —— 42 个测试文件分到多个 worker，
 * 各自往同一个 hash 文件 `writeFile`，Windows 上第二个句柄会被拒（EPERM）。
 *
 * 两个决定性验证：
 *   1. 把 TEMP 指到项目内，症状不变（只有降成单 worker 才消失，但耗时 6s → 45s）
 *   2. 裸 Node 对同一路径并发 `writeFile` 60 次：
 *      系统 %TEMP% 1/60 失败，项目内目录也是 1/60 失败
 *      → 与目录权限无关，就是并发写同一个文件
 *
 * vitest 2.1.9 的 `cacheFs` 是硬编码的（`createMethodsRPC(project, { cacheFs: true })`），
 * 没有配置项能关掉落盘缓存；升到 3.x 要重验 42 个文件，代价大于收益。
 *
 * ## 这个脚本的边界（重要）
 *
 * **不放宽测试标准**：任何一条 expect 失败都立即红，判据是 JSON 报告里的
 * `numFailedTests` / `numFailedTestSuites`，不是退出码。
 *
 * **只放行一种情况**：所有 spec 文件都跑完了、零用例失败，退出码非 0 且 stderr 里的
 * unhandled error 全部是 EPERM。数量对不上（2 个 unhandled 里只有 1 个 EPERM）
 * 一律按失败处理 —— 那说明还有别的真实未捕获异常被一起掩盖了。
 *
 * **文件数不足就重试，不放行**：EPERM 会打断 runner，让后面的文件根本不执行。
 * 实测那次只跑了 644/672 条（少了 2 个文件），JSON 里零失败但覆盖不全。
 * 这种只算"没跑成"，重试即可；重试仍不齐才算失败。
 *
 * 用法：
 *   node scripts/run-tests.mjs            # 等价 npm run test:ci
 *   node scripts/run-tests.mjs --bail=1   # 额外参数原样透传给 vitest
 */
import { spawnSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const passthrough = process.argv.slice(2);

/** 目录里应有的 spec 文件数 —— 「跑全了没有」的基准。 */
const expectedFiles = readdirSync(join(root, "tests")).filter((f) =>
  f.endsWith(".spec.ts"),
).length;

/** 传了 --bail 就是故意提前停，不做完整性检查。 */
const bailsEarly = passthrough.some((a) => a.startsWith("--bail"));

const MAX_ATTEMPTS = 3;

function runOnce() {
  const tmp = mkdtempSync(join(tmpdir(), "scia-vitest-"));
  const reportPath = join(tmp, "report.json");

  const result = spawnSync(
    process.execPath,
    [
      join(root, "node_modules", "vitest", "vitest.mjs"),
      "run",
      "--reporter=default",
      "--reporter=json",
      `--outputFile.json=${reportPath}`,
      ...passthrough,
    ],
    // stderr 用 pipe：既回显给人，也要拿来判断错误类型
    { cwd: root, stdio: ["inherit", "inherit", "pipe"], encoding: "utf-8" },
  );

  const stderr = result.stderr ?? "";
  if (stderr) process.stderr.write(stderr);

  let report = null;
  try {
    report = JSON.parse(readFileSync(reportPath, "utf-8"));
  } catch {
    /* 下面统一按「跑不起来」处理 */
  }
  rmSync(tmp, { recursive: true, force: true });

  return { status: result.status, stderr, report };
}

for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
  if (attempt > 1) {
    console.log(`\n[测试] 第 ${attempt}/${MAX_ATTEMPTS} 次尝试（上一次被 vitest 的临时文件竞态打断）…`);
  }

  const { status, stderr, report } = runOnce();

  if (report === null) {
    console.error(
      "\n[测试] 读不到 JSON 报告 —— vitest 没正常跑起来（配置错误 / 依赖缺失）。",
    );
    process.exit(1);
  }

  const failedTests = report.numFailedTests ?? 0;
  const failedSuites = report.numFailedTestSuites ?? 0;
  const passed = report.numPassedTests ?? 0;
  const ranFiles = (report.testResults ?? []).length;

  // ① 用例级失败：立即红，不重试（重试只会把真问题拖成偶发）
  if (failedTests > 0 || failedSuites > 0) {
    console.error(
      `\n[测试] 失败：${failedTests} 条用例 / ${failedSuites} 个文件。详情见上方 vitest 输出。`,
    );
    process.exit(1);
  }

  // ② 干净通过
  if (status === 0) {
    console.log(`\n[测试] 全部通过：${passed} 条用例 / ${ranFiles} 个文件。`);
    process.exit(0);
  }

  // ③ 文件数不足 → EPERM 打断了 runner，没跑完就不能算通过，重试
  if (!bailsEarly && ranFiles < expectedFiles) {
    console.warn(
      `[测试] 只跑了 ${ranFiles}/${expectedFiles} 个文件（${passed} 条用例），` +
        "被 vitest 的临时文件竞态打断，本轮结果不可用。",
    );
    continue;
  }

  // ④ 文件跑全了、零失败、退出码非 0 → 只可能是 unhandled error，精确认定
  const unhandledCount = (stderr.match(/Unhandled Error/g) || []).length;
  const epermCount = (stderr.match(/EPERM: operation not permitted, open/g) || []).length;

  if (unhandledCount > 0 && unhandledCount === epermCount) {
    console.warn(
      `\n[测试] ${passed} 条用例 / ${ranFiles} 个文件全部通过。退出码 ${status} 来自 vitest 自身的 ` +
        `${unhandledCount} 个 unhandled error：\n` +
        "       临时目录写模块缓存被拒（EPERM）—— vitest 在 Windows 上并发写同一文件的已知缺陷，\n" +
        "       与测试内容无关，已放行。详见 frontend/scripts/run-tests.mjs 顶部说明。",
    );
    process.exit(0);
  }

  console.error(
    `\n[测试] 退出码 ${status}，且存在无法归因的 unhandled error` +
      `（unhandled ${unhandledCount} 个，其中 EPERM ${epermCount} 个）。按失败处理。`,
  );
  process.exit(1);
}

console.error(
  `\n[测试] 连续 ${MAX_ATTEMPTS} 次都被 vitest 的临时文件竞态打断，没能跑全 ${expectedFiles} 个文件。\n` +
    "       这不是测试失败，但也拿不到可信结果。可按顺序试：\n" +
    "         1) 关掉杀毒软件的实时扫描后重跑\n" +
    "         2) npx vitest run --maxWorkers=1   （单 worker，避开并发写，约 45 秒）\n" +
    "         3) 清理后重装依赖：rm -rf node_modules && npm ci",
);
process.exit(1);
