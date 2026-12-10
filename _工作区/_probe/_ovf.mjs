import { launch } from "../_tool/_browser.mjs";
const [token] = process.argv.slice(2);
const pages = [["工作台","/"],["科研选题","/topics"],["文献检索","/search"],["文献库","/library"],["知识库","/knowledge"],
  ["阅读器","/reader"],["研究构思","/ideas"],["领域图谱","/graph"],["实验对比","/experiments"],
  ["科研绘图","/figures"],["问答","/qa"],["示意图","/schematic"],["视觉识别","/vision"],
  ["模型对比","/llm-compare"],["智能体","/agents"],["论文撰写","/papers"],["投稿管理","/submissions"],
  ["成果展示","/achievements"],["简报中心","/briefs"],["综述审阅","/reviews"],["反馈建议","/feedback"],
  ["领域知识","/domain"],["用户管理","/admin/users"],["导师管理","/admin/mentor"],["审计日志","/admin/audit-logs"]];
const b = await launch({ width: 1280, height: 800 });
const rows = [];
try {
  await b.login(token);
  for (const [name, path] of pages) {
    await b.goto(`http://127.0.0.1:8000${path}`, 4800);
    const r = await b.evaluate(`(() => {
      const m = document.querySelector(".layout__main");
      return m ? String(m.scrollHeight - m.clientHeight) : "-1";
    })()`, { awaitPromise: false });
    rows.push([name, path, Number(r)]);
  }
} finally { await b.close(); }

const ALLOW = ["/reviews", "/feedback", "/topics"];
console.log("口径：.layout__main scrollHeight - clientHeight（与基线快照 §3 一致）\n");
console.log("页面".padEnd(12) + "路径".padEnd(22) + "溢出".padStart(6) + "  名单");
console.log("-".repeat(52));
let bad = 0;
for (const [n, p, v] of rows) {
  const inList = ALLOW.includes(p);
  let tag = v > 2 ? (inList ? "允许" : "✗ 不在名单") : "✓";
  if (v > 2 && !inList) bad++;
  console.log(n.padEnd(12) + p.padEnd(22) + String(v).padStart(6) + "  " + tag);
}
console.log(`\n溢出页 ${rows.filter(r=>r[2]>2).length} 个，其中不在名单 ${bad} 个`);
