/** 找出"工作台到不了"的旧页面：它们分别是哪些工作台的视图。 */
import { launch } from "./_browser.mjs";
const b = await launch({ width: 1440, height: 900 });
try {
  await b.login(process.argv[2]);
  // 把每个旧路径映射到它所属工作台的哪个视图
  const M = {
    "/library":"/material?view=list","/reader":"/material?view=read","/qa":"/material?view=ask","/notes":"/material?view=note",
    "/topics":"/ideate?view=topic","/ideas":"/ideate?view=plan","/agents":"/ideate?view=discuss",
    "/experiments":"/verify?view=experiment","/figures":"/verify?view=figure",
    "/reviews":"/write?view=review","/papers":"/write?view=paper","/submissions":"/write?view=submit","/achievements":"/write?view=output",
  };
  console.log("旧路径 → 工作台对应视图");
  for (const [k, v] of Object.entries(M)) console.log("  " + k.padEnd(16) + "→ " + v);
  // 剩下没映射的
  const ALL = ["/search","/knowledge","/domain","/briefs","/graph","/vision","/llm-compare"];
  console.log("\n无对应视图（仍需兜底）:");
  ALL.forEach((p) => console.log("  " + p));
  await b.close();
} catch (e) { await b.close(); throw e; }
