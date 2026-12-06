/**
 * B3-7 RIS 导入的真实 HTTP 验收。
 *
 * ## 判据（计划表原话）
 *
 * 「三种 .ris 各导 3 条，字段进对（作者/年份/期刊/卷期页/DOI）」
 *
 * 三种 = EndNote / 知网 / 万方。它们的**字段名是同一套**，差异在给了哪些字段，
 * 所以生成的三份样本分别用：
 * - EndNote：`JO` 全名 + `KW` 关键词 + `SP`/`EP` 分开（UTF-8）
 * - 知网：`T2` 刊名 + `K1` 关键词（**GBK 编码** —— 这是最容易挂的一条）
 * - 万方：`JF` 刊名 + 年份带日期（UTF-8）
 *
 * ## 为什么不能只测 UTF-8
 *
 * 知网导出的中文 .ris 在中文 Windows 上默认 GBK。直接 `decode("utf-8")` 会把
 * 标题全变成替换字符，而**文件本身是好的** —— 这是最容易被误报成「格式不支持」的。
 *
 * 用法：node _verify-b3-7.mjs <token> <stamp>
 */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

const [token, stamp] = process.argv.slice(2);
if (!token || !stamp) {
  console.error("用法：node _verify-b3-7.mjs <token> <stamp>");
  process.exit(1);
}

const BASE = "http://127.0.0.1:8000/api/v1";
const H = { Authorization: `Bearer ${token}` };
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

// 现场生成（每轮字节都不同，避免被判重成上一轮的同一条）
execFileSync("D:/WEIA/venvs/scia-backend/Scripts/python.exe", ["_工作区/_b37/make.py", stamp]);

async function uploadRis(file, name) {
  const bytes = readFileSync(file);
  const form = new FormData();
  form.append("file", new Blob([bytes], { type: "application/x-research-info-systems" }), name);
  form.append("visibility", "private");
  form.append("tags", "b37验收");
  const resp = await fetch(`${BASE}/library/documents/upload`, {
    method: "POST",
    headers: H,
    body: form,
  });
  return { status: resp.status, body: await resp.json() };
}

/** 断言一条记录的关键字段。`expect` 里空值表示「这一家没给这个字段」。 */
function assertFields(label, item, expect) {
  const problems = [];
  if (item.authors.join("|") !== expect.authors.join("|")) {
    problems.push(`作者 ${JSON.stringify(item.authors)} ≠ ${JSON.stringify(expect.authors)}`);
  }
  if (item.year !== expect.year) problems.push(`年份 ${item.year} ≠ ${expect.year}`);
  if (item.venue !== expect.venue) problems.push(`期刊 ${item.venue} ≠ ${expect.venue}`);
  if (item.volume !== expect.volume) problems.push(`卷 ${item.volume} ≠ ${expect.volume}`);
  if (item.issue !== expect.issue) problems.push(`期 ${item.issue} ≠ ${expect.issue}`);
  if (item.pages !== expect.pages) problems.push(`页 ${item.pages} ≠ ${expect.pages}`);
  if (item.doi !== expect.doi) problems.push(`DOI ${item.doi} ≠ ${expect.doi}`);
  check(`${label} 字段全对`, problems.length === 0, problems.join("；"));
}

/* ---------------- ① EndNote（UTF-8，JO + KW） ---------------- */
console.log("\n=== ① EndNote（UTF-8） ===");
const en = await uploadRis(`_工作区/_b37/endnote-${stamp}.ris`, `endnote-${stamp}.ris`);
check("上传返回 201", en.status === 201, `HTTP ${en.status} ${en.body.code ?? ""}`);
check("导入 3 条", en.body.created?.length === 3, `${en.body.created?.length} 条`);
check(
  "来源记为 ris（与 bibtex 分开）",
  (en.body.created ?? []).every((i) => i.source_type === "ris" && i.source === "ris"),
  (en.body.created ?? [])[0]?.source_type ?? "-",
);
if ((en.body.created ?? []).length === 3) {
  assertFields("EndNote 第 1 条", en.body.created[0], {
    // "Smith, John1" → "John1 Smith"（与 BibTeX 同一口径）
    authors: ["John1 Smith", "Xiao1 Wang"],
    year: 2021,
    venue: "Additive Manufacturing",
    volume: "11",
    issue: "1",
    pages: "100-109",
    doi: `10.1016/j.b37.${stamp}.1`,
  });
  const kw = en.body.created[0].keywords ?? [];
  check("EndNote 关键词（KW）进来了", kw.includes("LPBF"), kw.join("/"));
  check("EndNote 摘要（AB）进来了", (en.body.created[0].abstract ?? "").length > 10);
}

/* ---------------- ② 知网（GBK，T2 + K1） ---------------- */
console.log("\n=== ② 知网（GBK 编码） ===");
const cn = await uploadRis(`_工作区/_b37/cnki-${stamp}.ris`, `cnki-${stamp}.ris`);
check("GBK 文件上传返回 201", cn.status === 201, `HTTP ${cn.status} ${cn.body.code ?? ""}`);
check("导入 3 条", cn.body.created?.length === 3, `${cn.body.created?.length} 条`);
if ((cn.body.created ?? []).length === 3) {
  const first = cn.body.created[0];
  // 中文必须完好：出现替换字符就说明编码没兜住
  check(
    "标题中文完好（没有替换字符）",
    first.title === `CNKI 中文条目 1 ${stamp}` && !first.title.includes("\uFFFD"),
    first.title,
  );
  assertFields("知网 第 1 条", first, {
    authors: ["张三1", "李四1"],
    year: 2021,
    venue: "材料工程", // 从 T2 取
    volume: "51",
    issue: "1",
    pages: "200-208",
    doi: `10.11868/j.b37.${stamp}.1`,
  });
  const kw = first.keywords ?? [];
  check("知网关键词（K1）进来了", kw.includes("增材制造"), kw.join("/"));
}

/* ---------------- ③ 万方（UTF-8，JF + 日期） ---------------- */
console.log("\n=== ③ 万方（UTF-8） ===");
const wf = await uploadRis(`_工作区/_b37/wanfang-${stamp}.ris`, `wanfang-${stamp}.ris`);
check("上传返回 201", wf.status === 201, `HTTP ${wf.status} ${wf.body.code ?? ""}`);
check("导入 3 条", wf.body.created?.length === 3, `${wf.body.created?.length} 条`);
if ((wf.body.created ?? []).length === 3) {
  assertFields("万方 第 1 条", wf.body.created[0], {
    authors: ["张三1", "李四1"],
    year: 2021,
    venue: "材料工程", // 从 JF 取
    volume: "51",
    issue: "1",
    pages: "200-208",
    // 万方用不同 DOI 前缀：三家 DOI 相同的话，第二家会被「按 DOI 判重」正确拦下，
    // 而那条判据（三家各导 3 条）就会看起来失败 —— 掩盖真正要验的字段映射
    doi: `10.3788/j.b37.${stamp}.1`,
  });
}

/* ---------------- ④ 重复导入：应被判重，不重复入库 ---------------- */
console.log("\n=== ④ 同一份再导一次 ===");
const again = await uploadRis(`_工作区/_b37/endnote-${stamp}.ris`, `endnote-${stamp}.ris`);
check("再导返回 201", again.status === 201);
check("没有新增（全部判重）", (again.body.created ?? []).length === 0, `${again.body.created?.length} 条`);
check(
  "判重原因是 DOI",
  (again.body.duplicates ?? []).length === 3 &&
    (again.body.duplicates ?? []).every((d) => d.reason === "doi"),
  (again.body.duplicates ?? []).map((d) => d.reason).join("/"),
);

/* ---------------- ⑤ 报错文案要点明格式 ---------------- */
console.log("\n=== ⑤ 无标题的 RIS 报错 ===");
const broken = `TY  - JOUR\nAU  - 没有标题\nPY  - 2024\nER  - \n`;
const form = new FormData();
form.append("file", new Blob([new TextEncoder().encode(broken)], { type: "text/plain" }), "broken.ris");
const bad = await fetch(`${BASE}/library/documents/upload`, { method: "POST", headers: H, body: form });
const badBody = await bad.json();
check("422", bad.status === 422, `HTTP ${bad.status}`);
check("报错文案点明是 RIS", (badBody.message ?? "").includes("RIS"), badBody.message ?? "-");

/* ---------------- 汇总 ---------------- */
const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) for (const f of failed) console.log("  ✗", f.name);
process.exit(failed.length === 0 ? 0 : 2);
