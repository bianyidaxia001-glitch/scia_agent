/** L2 三端权限：三个角色分别进 /material 与几个旧路径，确认不被踢。 */
import { launch } from "./_browser.mjs";

const CASES = [
  { role: "学生", email: "member-a@imut.edu.cn", pass: "Scia-A-2026" },
  { role: "导师", email: "mentor@imut.edu.cn", pass: "Scia2026demo" },
  { role: "管理", email: "admin@imut.edu.cn", pass: "Scia2026demo" },
];
const PATHS = ["/write", "/write?view=paper", "/write?view=submit", "/write?view=output", "/reviews", "/papers", "/submissions", "/achievements"];

async function token(email, pass) {
  const r = await fetch("http://127.0.0.1:8000/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password: pass }),
  });
  const d = await r.json();
  return d.access_token;
}

for (const c of CASES) {
  const t = await token(c.email, c.pass);
  if (!t) { console.log(c.role, "登录失败"); continue; }
  const b = await launch({ width: 1280, height: 860 });
  try {
    await b.login(t);
    const results = [];
    for (const p of PATHS) {
      await b.goto(`http://127.0.0.1:8000${p}`, 4200);
      const r = await b.evaluate(`(() => ({
        path: location.pathname,
        hasShell: !!document.querySelector('.wb__head'),
        h1: document.querySelector('.layout__main h1')?.textContent?.trim() ?? null,
        forbidden: document.body.textContent.includes('没有权限') || document.body.textContent.includes('403'),
      }))()`);
      results.push(`${p} → ${r.path}${r.forbidden ? " [403]" : ""} h1="${r.h1}"`);
    }
    console.log(`\n【${c.role}】`);
    results.forEach((x) => console.log("  " + x));
  } catch (e) {
    console.log(c.role, "异常", e.message);
  }
  await b.close();
}
