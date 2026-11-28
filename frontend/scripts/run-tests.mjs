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
import { mkdirSync, readdirSync, readFileSync, rmSync } from "node:fs";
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

/**
 * 最后一次兜底：单 worker。
 *
 * 前 3 次走默认并发（6 秒）。如果 3 次都被 EPERM 打断、没能跑全，说明这台机器
 * 现在写临时文件特别不稳 —— 与其报「拿不到可信结果」把人卡住，不如用单 worker
 * 跑一次：单进程内 `promises` Map 能去重，不会再有并发写，代价是 45 秒。
 *
 * 实测触发过一次：push 时 pre-push 跑了 3 次都不齐，把一次干净的推送挡了回去。
 */
const FALLBACK_ARGS = ["--maxWorkers=1", "--minWorkers=1"];
const TOTAL_ATTEMPTS = MAX_ATTEMPTS + 1;

function runOnce(extraArgs) {
  // 报告写到项目内一个**固定单文件**，不用系统临时目录。
  //
  // 理由是同一个病根：vitest 往 %TEMP% 写模块缓存会被拒（EPERM），虽然没有证据
  // 说报告文件也会被拒，但把可变因素挪走总归更稳。这里不存在并发写 ——
  // 每次运行只有一个进程写这一个文件，且路径固定（不随机），写完就读。
  const cacheDir = join(root, "node_modules", ".cache");
  mkdirSync(cacheDir, { recursive: true });
  const reportPath = join(cacheDir, "scia-vitest-report.json");
  rmSync(reportPath, { force: true }); // 上一次的残留不能让这次误判成「跑过了」

  const result = spawnSync(
    process.execPath,
    [
      join(root, "node_modules", "vitest", "vitest.mjs"),
      "run",
      "--reporter=default",
      "--reporter=json",
      `--outputFile.json=${reportPath}`,
      ...passthrough,
      ...extraArgs,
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
    /* 下面按「跑不起来」处理 */
  }
  rmSync(reportPath, { force: true });

  return { status: result.status, stderr, report };
}

let lastRanFiles = 0;

for (let attempt = 1; attempt <= TOTAL_ATTEMPTS; attempt++) {
  const fallback = attempt > MAX_ATTEMPTS;

  if (fallback) {
    console.warn(
      `\n[测试] 前 ${MAX_ATTEMPTS} 次都被 vitest 的临时文件竞态打断，` +
        "最后改用单 worker 兜底（约 45 秒，但不会再有并发写）。",
    );
  } else if (attempt > 1) {
    console.log(`\n[测试] 第 ${attempt}/${MAX_ATTEMPTS} 次尝试（上一次被 vitest 的临时文件竞态打断）…`);
  }

  const { status, stderr, report } = runOnce(fallback ? FALLBACK_ARGS : []);

  if (report === null) {
    // 以前这里直接 exit 1 —— 但「报告没写出来」本身也可能是文件系统抖动，
    // 和 EPERM 同源。最后一次仍然读不到，交给下面的汇总报错，别在中途判死。
    console.error(
      `[测试] 读不到 JSON 报告（第 ${attempt}/${TOTAL_ATTEMPTS} 次）。` +
        "可能是 vitest 没跑起来，也可能是报告文件没写出来。",
    );
    continue;
  }

  const failedTests = report.numFailedTests ?? 0;
  const failedSuites = report.numFailedTestSuites ?? 0;
  const passed = report.numPassedTests ?? 0;
  const ranFiles = (report.testResults ?? []).length;
  lastRanFiles = ranFiles;

  // ① 用例级失败：立即红，不重试（重试只会把真问题拖成偶发）
  if (failedTests > 0 || failedSuites > 0) {
    console.error(
      `\n[测试] 失败：${failedTests} 条用例 / ${failedSuites} 个文件。详情见上方 vitest 输出。`,
    );
    process.exit(1);
  }

  // ② 文件数不足 → 没跑完整，就不能算通过（重试）
  //
  // 这一条必须排在「status === 0」**前面**：退出码 0 只说明 vitest 自己没崩，
  // 不代表每个 spec 都执行了。漏跑的原因可能是 EPERM 打断 worker，也可能是
  // include 规则写错、文件被 .gitignore 挡住 —— 后者尤其危险，因为它是静默的，
  // 会让你以为「42 个文件全绿」，其实只跑了 40 个。
  if (!bailsEarly && ranFiles < expectedFiles) {
    console.warn(
      `[测试] 只跑了 ${ranFiles}/${expectedFiles} 个文件（${passed} 条用例），结果不完整。` +
        (status === 0 ? "（vitest 正常退出，但有文件没被执行）" : "（vitest 的临时文件竞态打断了 worker）"),
    );
    continue;
  }

  // ③ 文件齐了 + 干净退出 → 通过
  if (status === 0) {
    console.log(`\n[测试] 全部通过：${passed} 条用例 / ${ranFiles} 个文件。`);
    process.exit(0);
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
  `\n[测试] 连单 worker 兜底跑完都没凑齐 ${expectedFiles} 个文件（最后一次 ${lastRanFiles} 个）。\n` +
    "       这不是测试失败，但拿不到可信结果。按顺序试：\n" +
    "         1) 关掉杀毒软件的实时扫描后重跑\n" +
    "         2) 确认 tests/ 下没有语法错误的文件：npx vitest run --maxWorkers=1\n" +
    "         3) 清理后重装依赖：rm -rf node_modules && npm ci",
);
process.exit(1);
