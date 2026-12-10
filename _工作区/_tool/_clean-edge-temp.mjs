#!/usr/bin/env node
/**
 * 清理 Edge 临时 profile（2026-12-07）。
 *
 * ## 为什么需要这个工具，而不是"以后注意点"
 *
 * 本仓库的截图/验收脚本一共 87 个用过 `--user-data-dir=%TEMP%\edge-xxx`，
 * 其中绝大多数跑完不删。清过一次之后实测堆到 **375 个目录 / 1 GB+**，
 * 导致 Edge 报「Microsoft Edge 无法读取和写入其数据目录」并反复弹窗。
 *
 * 这个工具是可重复跑的：任何时候发现 Temp 又大了，跑一次就行。
 *
 * ## 用法
 *
 * ```bash
 * node _工作区/_clean-edge-temp.mjs            # 只报告
 * node _工作区/_clean-edge-temp.mjs --force    # 真的删
 * ```
 *
 * ## 只删能确认是"浏览器临时 profile"的目录
 *
 * 判据：目录名匹配 `^(scia-|edge-)`，且里面有 `Default` 或 `Local State`
 * （Chromium profile 的特征文件）。不按前缀硬删 —— 万一别的工具也用了
 * `edge-` 前缀但存着别的东西，删了就是事故。
 */
import { readdirSync, statSync } from "node:fs";
import { rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { existsSync } from "node:fs";
import { join } from "node:path";

const FORCE = process.argv.includes("--force");
const base = tmpdir();

const isProfile = (dir) => {
  // Chromium profile 的两个特征：`Local State` 文件，或 `Default` 子目录
  return existsSync(join(dir, "Local State")) || existsSync(join(dir, "Default"));
};

const candidates = [];
for (const name of readdirSync(base)) {
  if (!/^(scia-|edge-)/.test(name)) continue;
  const full = join(base, name);
  try {
    if (!statSync(full).isDirectory()) continue;
  } catch {
    continue;
  }
  if (!isProfile(full)) {
    console.log(`  跳过（不像浏览器 profile）：${name}`);
    continue;
  }
  candidates.push(full);
}

if (candidates.length === 0) {
  console.log("没有需要清理的 Edge 临时目录。");
  process.exit(0);
}

let bytes = 0;
let files = 0;
const sizeOf = (dir) => {
  let s = 0;
  let n = 0;
  const walk = (d) => {
    let entries;
    try {
      entries = readdirSync(d, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const p = join(d, e.name);
      if (e.isDirectory()) walk(p);
      else {
        try {
          s += statSync(p).size;
          n++;
        } catch {
          /* 已被删 */
        }
      }
    }
  };
  walk(dir);
  return [s, n];
};

for (const d of candidates) {
  const [s, n] = sizeOf(d);
  bytes += s;
  files += n;
}

console.log(`找到 ${candidates.length} 个 Edge 临时目录 / ${files} 个文件 / ${(bytes / 1024 / 1024).toFixed(1)} MB`);

if (!FORCE) {
  console.log("\n（只报告。加 --force 真的删）");
  for (const d of candidates.slice(0, 10)) console.log("  " + d);
  if (candidates.length > 10) console.log(`  … 另外 ${candidates.length - 10} 个`);
  process.exit(0);
}

let ok = 0;
let fail = 0;
for (const d of candidates) {
  let done = false;
  for (let i = 0; i < 3 && !done; i++) {
    try {
      rmSync(d, { recursive: true, force: true });
      done = !existsSync(d);
    } catch {
      /* 重试 */
    }
  }
  if (done) ok++;
  else fail++;
}

console.log(`\n删除 ${ok} 个${fail ? `，失败 ${fail} 个（可能有进程占用，关掉浏览器再跑）` : ""}`);
