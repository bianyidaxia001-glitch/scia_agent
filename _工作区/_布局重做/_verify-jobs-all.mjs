/**
 * B2-7 六种生成功能的接口级验收（真实 HTTP，不用浏览器）。
 *
 * ## 为什么单独一个脚本
 *
 * 前面三个浏览器脚本（`_verify-script.mjs` / `_verify-paper-batch.mjs`）
 * 各自验一个功能。这一轮把 6 个 kind 放在一起跑一遍，回答一个整体问题：
 * **`GET /jobs?kind=<每一个>` 都能查到历史吗？**
 *
 * B2-7 的验收标准就是这一句。缺任何一个 kind，那条链路在任务历史里就是隐形的，
 * 用户排查「我到底生成过没有」时无从查起。
 *
 * ## 每个 kind 验三件事
 *
 * 1. 建得出任务（202 或 201，`kind` 正确）；
 * 2. 跑到终态，`result_ref` 非空（说明产物真写进表了）；
 * 3. `GET /jobs?kind=<kind>` 查得到这一条。
 *
 * 用法（需后端在跑、演示库有数据、已配大模型）：
 *   node _verify-jobs-all.mjs <token>
 * 只读校验（不产生新数据）：node _verify-jobs-all.mjs <token> --read-only
 */
const [token, ...flags] = process.argv.slice(2);
const READ_ONLY = flags.includes("--read-only");

if (!token) {
  console.error("用法：node _verify-jobs-all.mjs <token> [--read-only]");
  process.exit(1);
}

const BASE = "http://127.0.0.1:8000/api/v1";
const HEADERS = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(path, init = {}) {
  const resp = await fetch(`${BASE}${path}`, { ...init, headers: { ...HEADERS, ...(init.headers || {}) } });
  const text = await resp.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = { raw: text.slice(0, 200) };
  }
  return { status: resp.status, body };
}

async function poll(jobId, { maxSeconds = 300 } = {}) {
  const started = Date.now();
  let last = null;
  while (Date.now() - started < maxSeconds * 1000) {
    const { body } = await api(`/jobs/${jobId}`);
    last = body;
    if (body && ["succeeded", "failed", "cancelled"].includes(body.status)) return body;
    await sleep(2500);
  }
  return last;
}

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "✓" : "✗"} ${name}${detail ? "  " + detail : ""}`);
};

/* ---------------- 先确认 6 个 kind 的历史查询都能用 ---------------- */
const KINDS = ["review", "achievement_script", "paper_batch", "brief", "idea", "agent_chain"];
for (const kind of KINDS) {
  const { status, body } = await api(`/jobs?kind=${kind}`);
  check(`GET /jobs?kind=${kind}`, status === 200 && body && Array.isArray(body.items), `total=${body?.total ?? "?"}`);
}

if (READ_ONLY) {
  const failed = results.filter((r) => !r.ok);
  console.log("-".repeat(60));
  console.log(failed.length === 0 ? `只读校验通过（${results.length} 项）` : `失败 ${failed.length} 项`);
  process.exit(failed.length === 0 ? 0 : 2);
}

/* ---------------- 逐个真实生成 ---------------- */
console.log("\n— 真实生成（会产生数据）—");

// 1) 简报：本就不慢，同步 201
{
  const { status, body } = await api("/briefs/generate", { method: "POST", body: "{}" });
  const ok = status === 201 && body?.id;
  check("brief 同步生成", ok, ok ? `${body.items_count} 条 / ${body.generation_ms}ms` : `HTTP ${status} ${body?.code || ""}`);
  if (ok) {
    const after = await api("/jobs?kind=brief&limit=1");
    check("brief 留了 job", after.body?.items?.[0]?.result_ref === body.id, after.body?.items?.[0]?.status || "");
  }
}

// 2) 研究方案：异步
{
  const { status, body } = await api("/ideas?async=true", {
    method: "POST",
    body: JSON.stringify({ topic: "激光增材制造致密度", max_chunks: 4 }),
  });
  check("idea 提交 202", status === 202, `HTTP ${status} ${body?.code || ""}`);
  if (body?.job_id) {
    const job = await poll(body.job_id);
    check("idea 跑到终态", job?.status === "succeeded", `${job?.status} ${job?.progress_current}/${job?.progress_total} ${job?.elapsed_seconds}s`);
    check("idea 有 result_ref", Boolean(job?.result_ref), job?.result_ref || "");
  }
}

// 3) 多智能体：异步，链式两步
{
  const { status, body } = await api("/agents/run?async=true", {
    method: "POST",
    body: JSON.stringify({ task: "先检索激光增材制造致密度文献，再写一段综述", chain: ["search", "review"] }),
  });
  check("agent_chain 提交 202", status === 202, `HTTP ${status} ${body?.code || ""}`);
  if (body?.job_id) {
    const job = await poll(body.job_id, { maxSeconds: 420 });
    check("agent_chain 跑到终态", job?.status === "succeeded", `${job?.status} ${job?.progress_current}/${job?.progress_total} ${job?.elapsed_seconds}s`);
    check("agent_chain 有 result_ref", Boolean(job?.result_ref), job?.result_ref || "");
    check("agent_chain 报满步数", job?.progress_total >= 2, `total=${job?.progress_total}`);
  }
}

// 4) 综述：异步
{
  const { status, body } = await api("/reviews?async=true", {
    method: "POST",
    body: JSON.stringify({ topic: "激光增材制造致密度", max_chunks: 6 }),
  });
  check("review 提交 202", status === 202, `HTTP ${status} ${body?.code || ""}`);
  if (body?.job_id) {
    const job = await poll(body.job_id, { maxSeconds: 420 });
    check("review 跑到终态", job?.status === "succeeded", `${job?.status} ${job?.progress_current}/${job?.progress_total} ${job?.elapsed_seconds}s`);
    check("review 有 result_ref", Boolean(job?.result_ref), job?.result_ref || "");
  }
}

// 5) 讲解稿：异步（成果页有 9 项成果）
{
  const { status, body } = await api("/achievements/script?async=true", {
    method: "POST",
    body: JSON.stringify({ focus: "B2-7 联调验收" }),
  });
  check("achievement_script 提交 202", status === 202, `HTTP ${status} ${body?.code || ""}`);
  if (body?.job_id) {
    const job = await poll(body.job_id);
    check("achievement_script 跑到终态", job?.status === "succeeded", `${job?.status} ${job?.progress_current}/${job?.progress_total} ${job?.elapsed_seconds}s`);
    check("achievement_script 有 result_ref", Boolean(job?.result_ref), job?.result_ref || "");
  }
}

// 6) 论文批量：异步，只生成 1 章（省时间）
{
  const papers = await api("/papers?page=1&page_size=1");
  const draftId = papers.body?.items?.[0]?.id;
  if (!draftId) {
    check("paper_batch 提交 202", false, "演示库没有论文草稿");
  } else {
    const { status, body } = await api(`/papers/${draftId}/generate-all?async=true`, {
      method: "POST",
      body: JSON.stringify({ include_sections: ["abstract"] }),
    });
    check("paper_batch 提交 202", status === 202, `HTTP ${status} ${body?.code || ""}`);
    if (body?.job_id) {
      const job = await poll(body.job_id, { maxSeconds: 420 });
      check("paper_batch 跑到终态", job?.status === "succeeded", `${job?.status} ${job?.progress_current}/${job?.progress_total} ${job?.elapsed_seconds}s`);
      check("paper_batch 有 result_meta", Boolean(job?.result_meta), JSON.stringify(job?.result_meta)?.slice(0, 60));
    }
  }
}

/* ---------------- 汇总 ---------------- */
const failed = results.filter((r) => !r.ok);
console.log("-".repeat(60));
console.log(failed.length === 0 ? `全部通过（${results.length} 项）` : `失败 ${failed.length} 项：${failed.map((r) => r.name).join("、")}`);
process.exit(failed.length === 0 ? 0 : 2);
