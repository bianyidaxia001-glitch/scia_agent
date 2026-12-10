/**
 * 演示账号（2026-12-07 立）。
 *
 * ## 为什么要有这个文件
 *
 * 体检脚本原来一律用 `member-a`（学生）。而 `/admin/users`、`/admin/mentor`、
 * `/admin/audit-logs` 三页需要管理员角色 —— 学生进去会被路由守卫重定向到
 * `/forbidden`。
 *
 * 于是出现了一个**极难发现的假绿**：脚本没有任何报错，只是量到了 403 页面。
 * 「24 页全部 ✓」里，有 3 页量的根本不是那个页面。加上落点断言后才暴露。
 *
 * ## 口径
 *
 * `roleFor(path)` 返回该页需要的角色；脚本按角色换 token。
 * 新增页面时**只改这一张表**，不要在各脚本里各写一份。
 */

export const ACCOUNTS = {
  member: { email: "member-a@imut.edu.cn", password: "Scia-A-2026" },
  admin: { email: "admin@imut.edu.cn", password: "Scia2026demo" },
  mentor: { email: "mentor@imut.edu.cn", password: "Scia2026demo" },
};

/** 需要管理员权限的路径前缀。其余一律用 member。 */
const ADMIN_PREFIXES = ["/admin"];

/** 需要导师权限的路径（目前没有单独的导师页，先留空）。
 *  注意 `/mentor` 是导师**看学生**的入口，学生角色也能进自己的那份，所以不算。 */
const MENTOR_PREFIXES = [];

export function roleFor(path) {
  const p = path.startsWith("/") ? path : `/${path}`;
  if (ADMIN_PREFIXES.some((x) => p === x || p.startsWith(`${x}/`))) return "admin";
  if (MENTOR_PREFIXES.some((x) => p === x || p.startsWith(`${x}/`))) return "mentor";
  return "member";
}

/** 取 token（每个角色只登录一次，进程内缓存）。`base` 由调用方传，便于指向别的实例。 */
const cache = new Map();
export async function tokenFor(role, base = "http://127.0.0.1:8000") {
  const key = `${base}|${role}`;
  if (cache.has(key)) return cache.get(key);
  const acc = ACCOUNTS[role];
  if (!acc) throw new Error(`未知角色 ${role}（可选：${Object.keys(ACCOUNTS).join(" / ")}）`);
  const r = await fetch(`${base}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: acc.email, password: acc.password }),
  });
  if (!r.ok) throw new Error(`${role} 登录失败：HTTP ${r.status}`);
  const d = await r.json();
  cache.set(key, d.access_token);
  return d.access_token;
}
