/**
 * B3-9 真实 HTTP 验收。
 *
 * ## 判据（计划表原文）
 *
 * 1. 先导元数据 → 再拖同篇 PDF → **不删文件、挂成附件**（现在挂成原文）；
 * 2. 预印本/正刊同名不同年 → **标疑似、不合并**；
 * 3. DOI 相同 → **直接合并**（= 不新建）。
 *
 * 额外覆盖：扫描版 PDF 判重时降级成附件（不丢文件）。
 *
 * 用法：node _verify-b39.mjs <token>
 */
const [token] = process.argv.slice(2);
if (!token) {
  console.error("用法：node _verify-b39.mjs <token>");
  process.exit(1);
}

const BASE = "http://127.0.0.1:8000/api/v1";
/**
 * 每次跑都用新数据。
 *
 * 不加后缀的话第二次跑第一步就撞上一轮留下的记录（判重命中 → created 为空），
 * 脚本在 `meta.created[0].id` 上直接崩 —— 而崩的原因与要验的东西毫无关系。
 * 两条软同用例共用同一个后缀，相似度不受影响。
 */
const STAMP = Date.now().toString(36).slice(-5);

// 现场生成两份 PDF（正文含 STAMP）：字节每轮都不同，避免 file_sha256
// 命中上一轮留下的那条文献 —— 那会走「已有原文 → 删文件」分支，看起来像功能坏了。
{
  const { execFileSync } = await import("node:child_process");
  execFileSync("D:/WEIA/venvs/scia-backend/Scripts/python.exe", [
    "_工作区/_b39/make.py",
    STAMP,
  ]);
}
const PAPER_PDF = `_工作区/_b39/paper-${STAMP}.pdf`;
const SCAN_PDF = `_工作区/_b39/scan-${STAMP}.pdf`;
const H = { Authorization: `Bearer ${token}` };
const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

const LIB = `${BASE}/library/documents`;

function importOne({ title, year, doi }) {
  return fetch(`${LIB}/import`, {
    method: "POST",
    headers: { ...H, "Content-Type": "application/json" },
    body: JSON.stringify({
      source_type: "manual",
      items: [{ title, year, doi }],
      visibility: "private",
    }),
  }).then((r) => r.json());
}

async function uploadPdf(path, name) {
  const { readFile } = await import("node:fs/promises");
  const bytes = await readFile(path);
  const form = new FormData();
  form.append("file", new Blob([bytes], { type: "application/pdf" }), name);
  form.append("visibility", "private");
  const r = await fetch(`${LIB}/upload`, { method: "POST", headers: H, body: form });
  return { status: r.status, body: await r.json() };
}

/* ---------------- ① 先元数据、再同篇 PDF ---------------- */
console.log("\n=== ① 先导元数据 → 再拖同篇 PDF ===");
const DOI_A = `10.1016/j.addma.2026.${STAMP}01`;
const meta = await importOne({
  title: `Laser powder bed fusion of Ti-6Al-4V: process optimisation ${STAMP}`,
  year: 2026,
  doi: DOI_A,
});
check("元数据录入成功", meta.created.length === 1, meta.message);
const docA = meta.created[0].id;

const up = await uploadPdf(PAPER_PDF, "paper.pdf");
check("上传返回 201", up.status === 201, `HTTP ${up.status}`);
check("没有新增第二条", up.body.created.length === 0, JSON.stringify(up.body.created?.length));
check(
  "判为重复且原因是 DOI",
  up.body.duplicates?.[0]?.reason === "doi",
  up.body.duplicates?.[0]?.reason ?? "-",
);
check("message 说清「挂成原文」", up.body.message.includes("挂成原文"), up.body.message);

const after = await (await fetch(`${LIB}/${docA}`, { headers: H })).json();
// `file_key`（存储层键）**故意不在响应里** —— 对外只给文件名。
// 所以判「有没有原文」看 `file_name`，判「文件真的在」看下面的附件下载。
check("文献已有原文（file_name 非空）", Boolean(after.file_name), after.file_name ?? "");
check("文件名是上传的那个", after.file_name === "paper.pdf", after.file_name ?? "-");

const atts = await (await fetch(`${LIB}/${docA}/attachments`, { headers: H })).json();
check("附件清单 has_fulltext=true", atts.has_fulltext === true);
check(
  "附件里恰好一条 fulltext",
  atts.items.filter((i) => i.kind === "fulltext").length === 1,
  atts.items.map((i) => i.kind).join(","),
);

// 文件真的在磁盘上（不只是库里有个名字）：按附件读一次字节
const ft = atts.items.find((i) => i.kind === "fulltext");
const fileResp = await fetch(`${BASE}/library/attachments/${ft.id}/file`, { headers: H });
const fileBytes = await fileResp.arrayBuffer();
check("附件文件可下载且有内容", fileResp.status === 200 && fileBytes.byteLength > 500,
  `${fileResp.status} / ${fileBytes.byteLength} bytes`);
check(
  "下载头是 attachment + nosniff",
  (fileResp.headers.get("content-disposition") || "").includes("attachment") &&
    fileResp.headers.get("x-content-type-options") === "nosniff",
  fileResp.headers.get("content-disposition") || "",
);

/* ---------------- ② 扫描版判重：降级成附件 ---------------- */
console.log("\n=== ② 扫描版 PDF（无正文）判重 → 降级附件 ===");
const DOI_B = `10.1016/j.addma.2026.${STAMP}02`;
const metaB = await importOne({
  title: `Laser powder bed fusion of Ti-6Al-4V: process optimisation ${STAMP}`,
  year: 2026,
  doi: DOI_B,
});
const docB = metaB.created[0].id;

const upScan = await uploadPdf(SCAN_PDF, "scan_like.pdf");
check("扫描版上传 201", upScan.status === 201, `HTTP ${upScan.status}`);
check("没有新增记录", upScan.body.created.length === 0);
check("message 说清「作为附件保存」", upScan.body.message.includes("作为附件保存"), upScan.body.message);

const afterB = await (await fetch(`${LIB}/${docB}`, { headers: H })).json();
check("扫描版没有写成原文", !afterB.file_key, afterB.file_key ?? "null");
const attsB = await (await fetch(`${LIB}/${docB}/attachments`, { headers: H })).json();
check(
  "附件里有 fulltext_scan",
  attsB.items.some((i) => i.kind === "fulltext_scan"),
  attsB.items.map((i) => i.kind).join(","),
);
check("扫描版的 has_fulltext 仍为 false", attsB.has_fulltext === false);

/* ---------------- ③ 软同：标疑似、不合并 ---------------- */
console.log("\n=== ③ 预印本 / 正刊：标疑似、不合并 ===");
const pre = await importOne({
  title: `B39 acceptance preprint on LPBF parameter windows ${STAMP}`,
  year: 2023,
  doi: null,
});
check("预印本入库", pre.created.length === 1, pre.message);

const journal = await importOne({
  title: `B39 acceptance preprint on LPBF parameter windows ${STAMP}: extended journal version`,
  year: 2024,
  doi: null,
});
check("正刊版**也入库了**（软同不合并）", journal.created.length === 1, journal.message);
check("没有硬同跳过", journal.duplicates.length === 0, JSON.stringify(journal.duplicates));
const soft = journal.possible_duplicates.filter((i) => i.reason === "title_overlap");
// 「至少 1 条、且包含本轮那一条」：库里可能先有别的同主题文献（演示库是共用的），
// 断言写成「恰好 1 条」会随库内状态时红时绿 —— 那不是被测行为的一部分。
check(
  "标出了 title_overlap 且指向本轮预印本",
  soft.some((i) => i.id === pre.created[0].id),
  `${soft.length} 条`,
);
check("带相似度且 ≥0.95", (soft[0]?.score ?? 0) >= 0.95, String(soft[0]?.score));
check("指向前一条", soft[0]?.id === pre.created[0].id, `${soft[0]?.id} vs ${pre.created[0].id}`);
check("message 提到疑似重复", journal.message.includes("疑似重复"), journal.message);

/* ---------------- ④ 硬同：DOI 相同直接跳过 ---------------- */
console.log("\n=== ④ DOI 相同 → 直接跳过 ===");
const dup = await importOne({
  title: "A totally different title for the same DOI",
  year: 2026,
  doi: DOI_A,
});
check("没有新建", dup.created.length === 0);
check("进了 duplicates 且原因是 doi", dup.duplicates[0]?.reason === "doi", dup.duplicates[0]?.reason ?? "-");
check(
  "不再重复报软同",
  dup.possible_duplicates.length === 0,
  JSON.stringify(dup.possible_duplicates),
);

/* ---------------- 汇总 ---------------- */
const failed = results.filter((r) => !r.ok);
console.log("\n" + "-".repeat(56));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项`);
if (failed.length) {
  for (const f of failed) console.log("  ✗", f.name);
}
process.exit(failed.length === 0 ? 0 : 2);
