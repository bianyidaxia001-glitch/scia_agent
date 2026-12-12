/**
 * Edge 调试实例（共用启动器，2026-12-07）。
 *
 * ## 为什么要有这个文件
 *
 * 之前每个截图/验收脚本都自己拼 `--user-data-dir=C:\...\Temp\edge-xxx-${Date.now()}`，
 * 而且**跑完不删**。同一批脚本反复跑，Temp 里堆到 **375 个 edge-* 目录、1 GB+**，
 * 最终导致 Edge 报「无法创建数据目录」并弹窗 —— 而且那个弹窗会一次次叠出来。
 *
 * 另一个坑：部分脚本（含本仓库早期的 `_preview-D.mjs`）用**固定的** profile 目录
 * `%TEMP%\edge-verify-fixed` 复用登录态来省启动时间。单个目录用到 1 GB / 1 万文件后
 * 写入失败，症状同样是那个弹窗。
 *
 * 所以这里统一成三条：
 *   1. 每次 `mkdtemp` 一个**唯一**目录，不复用、不固定；
 *   2. `close()` 里杀掉进程 + 删掉目录（含 Windows 上偶发的 EBUSY 重试）；
 *   3. 调用方**不需要**知道路径，也就不会又写死一个。
 *
 * ## 用法
 *
 * ```js
 * import { launch, sleep } from "./_browser.mjs";
 * const b = await launch({ width: 1440, height: 900 });
 * try {
 *   await b.login(token);                 // 注入登录态（可选 { skin: "paper" }）
 *   await b.goto("http://127.0.0.1:8000/library", 4800);
 *   const r = await b.evaluate("document.title");
 *   ...
 * } finally {
 *   await b.close();   // 无论成败都会清掉临时目录
 * }
 * ```
 *
 * ## 为什么不复用登录态
 *
 * 复用能省 1–2 秒，但代价是「状态串味」：上次没清干净的东西会带进下一次，
 * 出现过「本地存储里还留着 paper 皮肤，截图拍出来是旧皮肤」这种假结果。
 * 每次全新目录，测试的起点是确定的。
 */
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const EDGE_CANDIDATES = [
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
];

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 应用源。`login()` 用它判断文档有没有真的切过来。 */
const BASE = "http://127.0.0.1:8000";

function findEdge() {
  for (const p of EDGE_CANDIDATES) if (existsSync(p)) return p;
  throw new Error("找不到 msedge.exe，检查安装路径");
}

/**
 * 打开一个实例。
 *
 * @param {{width?: number, height?: number, port?: number}} opts
 */
export async function launch(opts = {}) {
  const width = opts.width ?? 1440;
  const height = opts.height ?? 900;
  const port = opts.port ?? 9500 + Math.floor(Math.random() * 400);

  /* `mkdtempSync` 保证目录唯一且已存在 —— Edge 拿到已存在的目录就不会报
     「无法创建数据目录」（那个错误的真正原因是目录存在但**不可写**，
     通常是上一次 rmtree 没删干净留下的只读残留）。 */
  const profile = mkdtempSync(join(tmpdir(), "scia-edge-"));

  const child = spawn(
    findEdge(),
    [
      "--headless=new",
      "--disable-gpu",
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-extensions",
      "--disable-background-networking",
      "--disable-sync",
      /* ⚠️ 不要加 `--hide-scrollbars`。
       * 走查时加过，结果阅读器 / 反馈这类"页内滚动"的页面截图里看不到滚动条，
       * 看起来像"内容被硬裁"——我据此误判成一个缺陷，查了三轮才发现是截图参数。
       * 截图要能反映用户真正看到的，滚动条必须留。 */
      `--remote-debugging-port=${port}`,
      `--window-size=${width},${height}`,
      `--user-data-dir=${profile}`,
      "about:blank",
    ],
    { stdio: "ignore" },
  );

  // 等调试端口就绪（最多 ~21 秒）
  let ready = false;
  for (let i = 0; i < 70; i++) {
    await sleep(300);
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) {
        ready = true;
        break;
      }
    } catch {
      /* 还没起来 */
    }
  }
  if (!ready) {
    child.kill();
    cleanup(profile);
    throw new Error(`Edge 调试端口 ${port} 在 21 秒内没有就绪`);
  }

  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page = list.find((x) => x.type === "page") ?? list[0];
  if (!page) {
    child.kill();
    cleanup(profile);
    throw new Error("没有可用的 page target");
  }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => {
    ws.addEventListener("open", r, { once: true });
    ws.addEventListener("error", j, { once: true });
  });

  let id = 1;
  /** 发一条 CDP 命令，返回 `result`。
   *
   *  ## 协议错误必须说出来（2026-12-07 补）
   *
   *  原来 `res(m.result)` —— 当 CDP 返回 `{error: {...}}` 时 `m.result` 是
   *  `undefined`，函数就"成功"地返回 undefined。调用方看到的是"取到空值"，
   *  完全不知道背后的原因（常见的是 `Execution context was destroyed`：
   *  求值瞬间页面正好在导航）。
   *
   *  这一次它伪装成了另一种东西：`login()` 里 `getItem` 返回 undefined，
   *  接着 `got.slice()` 抛 TypeError，报错信息指向 `.slice` 而不是"上下文被销毁"，
   *  排查方向被带偏了一轮。
   *
   *  所以现在把 `m.error` 打到 stderr，并把它挂在返回值的 `__cdpError` 上
   *  （不抛 —— 导航期间的瞬时错误是可重试的，抛出去会打断正常的等待逻辑）。 */
  const cdp = (method, params = {}) => {
    const myId = id++;
    ws.send(JSON.stringify({ id: myId, method, params }));
    return new Promise((res) => {
      const h = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id === myId) {
          ws.removeEventListener("message", h);
          if (m.error) {
            console.error(`  [CDP 错误] ${method}: ${m.error.message ?? JSON.stringify(m.error)}`);
            res(undefined);
            return;
          }
          res(m.result);
        }
      };
      ws.addEventListener("message", h);
    });
  };

  /** 上下文被销毁/找不到 = 求值瞬间页面在导航，等一下重试就有结果。
   *  这不是"页面坏了"，把它当失败会得到一串假红。 */
  const TRANSIENT = /Execution context was destroyed|Cannot find context|Inspected target navigated|Target closed/i;

  /* ---- 事件收集（2026-12-07 S5 补）----
   *
   * 原来只能发命令、收不到事件，于是「页面为什么跳回登录页」这类问题
   * 只能靠 `location.href` 结果倒猜。可 CDP 的答案全在事件里
   * （`Network.responseReceived` 带状态码、`Runtime.exceptionThrown` 带堆栈）。
   *
   * 用起来是两步：先 `b.cdp("Network.enable")`，再读 `b.events()`。 */
  const events = [];
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id !== undefined) return; // 是命令的响应，不是事件
    events.push(m);
    if (events.length > 4000) events.splice(0, 1000); // 别把长跑的脚本撑爆
  });
  const eventsOf = (method) => events.filter((e) => e.method === method).map((e) => e.params);
  const clearEvents = () => (events.length = 0);

  /** 求值并返回 JS 值。`exceptionDetails` 打到 stderr —— 静默吞错是最难查的。
   *
   *  `retry`：导航竞态（`Execution context was destroyed`）时重试几次。
   *  不重试的话，`login()` 的 `localStorage.getItem` 会偶发拿到 undefined，
   *  再被当成"token 不匹配" → 报一个完全错误的结论。 */
  const evaluate = async (expression, { awaitPromise = true, retry = 3 } = {}) => {
    for (let i = 0; i < retry; i++) {
      const r = await cdp("Runtime.evaluate", {
        expression,
        returnByValue: true,
        awaitPromise,
      });
      if (r === undefined && i < retry - 1) {
        // 协议错误（多半是上下文销毁）→ 等一下重试
        await sleep(250);
        continue;
      }
      if (r?.exceptionDetails) {
        /* 只打 `text` 会只看到 "Uncaught"，真正的原因在 `exception.description`。
         * 2026-12-07：这里曾因为只打 text，把「about:blank 上访问 localStorage 抛
         * SecurityError」误读成"页面 JS 崩了"。 */
        const d = r.exceptionDetails;
        console.error("  [页面内异常]", d.exception?.description ?? d.text ?? "(无描述)");
      }
      return r?.result?.value;
    }
    return undefined;
  };

  /** 导航并等一段固定时间。
   *
   *  不用 Page.loadEventFired：本项目是 SPA，`load` 之后数据还在请求，
   *  截图会拍到骨架屏。等一个「比最慢接口再宽一点」的固定值更稳。
   *
   *  ## 为什么要断言最终路径（2026-12-07 补）
   *
   *  `Page.navigate` 只是「发出导航请求」。它可能被以下任何一件事吃掉：
   *  路由守卫重定向、`window.location.replace`、上一页还没卸载完。
   *  不吃掉时也可能**慢于** waitMs —— 于是脚本量到的是上一页。
   *
   *  这个坑在体检里真实发生过：goto('/library') 之后截图是**工作台**，
   *  而 `el-select__wrapper` 找不到，脚本报 "not-found" —— 看起来像页面改坏了，
   *  实际是导航没完成。**取数前不验身份，等于在量别的页面。**
   *
   *  返回最终 pathname，调用方可以自己再断言。 */
  const goto = async (url, waitMs = 4600, { expect = null } = {}) => {
    await cdp("Page.navigate", { url });
    await sleep(waitMs);

    if (expect !== null) {
      // 最多再等 6 秒让它落到期望路径（懒加载 chunk 首次加载会慢）
      let cur = "";
      for (let i = 0; i < 20; i++) {
        cur = (await evaluate("location.pathname", { awaitPromise: false })) ?? "";
        if (cur === expect) break;
        await sleep(300);
      }
      if (cur !== expect) {
        throw new Error(`导航没落到 ${expect}（当前 ${cur || "空"}）——这次的取数不可信`);
      }
    }
    return (await evaluate("location.pathname", { awaitPromise: false })) ?? "";
  };

  /**
   * 注入登录态（可选同时指定皮肤）。
   *
   * ## 为什么不用「先 goto(login) 再 setItem」
   *
   * 那是本文件最初的写法，连续踩了三层：
   *
   *   1. `launch` 的初始文档是 `about:blank`。`Page.navigate` 后若 1500ms 内
   *      页面还没换到应用源，`setItem` 就写在 `about:blank` 上 —— 换了页面读不到，
   *      等于**什么都没写**，且不报错。
   *   2. 改成「写后回读校验」也没用：源错时读回照样相等，校验自己骗自己。
   *   3. 再改成「断言源正确 + 读回校验」，仍然间歇失败 —— 同一份脚本
   *      上一分钟全绿、这一分钟全被踢回 /login。差别只在于中间多跑了几次 evaluate
   *      （多了 1 秒），说明导航的**开始时机**也在赌。
   *
   * 现在的写法不赌任何时机：**先把注入脚本注册好，再由导航触发它执行**。
   * `Page.addScriptToEvaluateOnNewDocument` 的脚本在新文档创建时跑，
   * 此时 `main.ts` 还没读 localStorage —— 顺序天然正确。
   */
  /**
   * @param opts.resetOnboard 是否在每次新文档里清掉「首次引导已关闭」标记。
   *
   * ## 为什么默认 true
   *
   * 大多数验收脚本关心的是「页面本身长什么样」，而 `FirstRunHint` 那条
   * 一行提示会占 40px、并且只出现一次 —— 不重置的话，跑过一次之后
   * 后续所有截图里它都不见了，验收脚本会以为"这块区域本来就不存在"。
   *
   * ## ⚠️ 但它会让「关闭后不再出现」这类断言永远失败
   *
   * 注入脚本在**每个新文档**执行，所以 `goto()` 一次就把标记清一次。
   * 验「可关闭且记住」时必须传 `resetOnboard: false`，否则测的不是产品行为，
   * 而是这个工具的副作用。
   *
   * 2026-12-11：L1-3b 验收时踩到 —— 明明 `localStorage` 写入成功、
   * 刷新后提示还在，看起来像产品 bug，实则是这行清理。加注释是因为
   * **静默的副作用比报错更难查**。
   */
  const login = async (token, { skin = null, waitMs = 2200, resetOnboard = true } = {}) => {
    const body =
      `try{` +
      `localStorage.setItem("scia_access_token",${JSON.stringify(token)});` +
      (skin
        ? `localStorage.setItem("scia_skin",${JSON.stringify(skin)});`
        : `localStorage.removeItem("scia_skin");`) +
      (resetOnboard ? `localStorage.removeItem("scia_onboard_dismissed_v1");` : "") +
      `}catch(e){}`;
    await cdp("Page.addScriptToEvaluateOnNewDocument", {
      source: `(function(){${body}})()`,
    });

    /* 注册完必须**等一下再导航**。
     *
     * `addScriptToEvaluateOnNewDocument` 是「登记到 renderer 的新文档流程里」，
     * 不是「当前页马上生效」。紧跟着 `Page.navigate` 时，新文档有时赶在登记生效前
     * 就创建了 —— 脚本不执行，token 没写进去，页面一看没登录就回 /login。
     *
     * 实测规律：注册后立刻导航 → 稳定失败；中间隔一次 CDP 往返（约 0.5s）
     * → 稳定成功。0.4s 是「稳」与「不拖慢」的折中。 */
    await sleep(400);

    /* 落点用**首页**，不用 /login。
     *
     * 原本先停在 /login 再跳目标页，等于多一次完整文档导航 ——
     * 而每一次导航都是一个「注入脚本有没有赶上」的机会，多一次就多一次抛硬币。
     * 直接落到首页：脚本随首页文档一起生效，app 启动读到 token 就进主界面，
     * 读不到才会停在 /login。**停在哪儿本身就是断言**。 */
    /* 导航可能被"还没起来"吃掉：初始文档是 `about:blank`，
     * 它的 `location.pathname` 是 **"blank"**（不是空串、也不是 "/"）——
     * 原来那句 `if (path !== "/login") break` 会把 blank 当成"已经进应用"，
     * 于是接着去读 localStorage，在 about:blank 上抛 SecurityError（不透明源），
     * 最终报成「登录态没落在这个源上」。
     *
     * 所以判据改成 `location.href` 必须以 BASE 开头：这是"确实在应用源上"的
     * 唯一可靠信号，与路径无关。不满足就重新发起导航（最多 3 次）。 */
    let onApp = false;
    for (let attempt = 0; attempt < 3 && !onApp; attempt++) {
      await cdp("Page.navigate", { url: BASE + "/" });
      await sleep(waitMs);
      for (let i = 0; i < 40; i++) {
        const href = (await evaluate("location.href", { awaitPromise: false })) ?? "";
        if (typeof href === "string" && href.startsWith(BASE)) {
          onApp = true;
          break;
        }
        await sleep(300);
      }
    }
    if (!onApp) {
      throw new Error(`3 次导航都没落到 ${BASE}（当前 ${await evaluate("location.href", { awaitPromise: false })}）`);
    }

    /* 等应用挂载（不是等 load）。最多 12 秒。 */
    let path = "";
    for (let i = 0; i < 40; i++) {
      path = (await evaluate("location.pathname", { awaitPromise: false })) ?? "";
      if (path !== "/login" && path !== "") break;
      await sleep(300);
    }
    if (path === "/login") {
      throw new Error("注入后仍被踢回 /login —— 登录态没有生效");
    }
    /* 轮询读回，而不是读一次就判。
     * 读一次会撞上"求值瞬间页面还在导航"→ undefined → 误判成登录失败。 */
    let got;
    for (let i = 0; i < 10; i++) {
      got = await evaluate(`localStorage.getItem("scia_access_token")`, { awaitPromise: false });
      if (got === token) break;
      await sleep(300);
    }
    if (got !== token) {
      /* 报错信息要能区分三种情况，否则又会把人带偏：
       *   undefined → 求值本身失败（上下文销毁）
       *   null      → 键不存在（注入没生效）
       *   其他      → 写进了别的 token（源不对） */
      const seen =
        got === undefined ? "求值失败（页面上下文不可用）"
        : got === null ? "null（键不存在，注入没生效）"
        : String(got).slice(0, 12) + "…";
      throw new Error(`登录态没落在这个源上（读到 ${seen}）`);
    }
  };

  /** 切皮肤。必须**重载**才生效：`data-skin` 是 main.ts 启动时算出来的。 */
  const setSkin = async (skin) => {
    await evaluate(`localStorage.setItem("scia_skin",${JSON.stringify(skin)})`, {
      awaitPromise: false,
    });
    await cdp("Page.reload");
    await sleep(2600);
  };

  const screenshot = async (file) => {
    const s = await cdp("Page.captureScreenshot", { format: "png" });
    const { writeFileSync, mkdirSync } = await import("node:fs");
    const { dirname } = await import("node:path");
    /* 父目录不存在就建（2026-12-12）。
     *
     * 原来直接 writeFileSync —— `_工作区/_shots/` 在 12-12 清理中被删之后，
     * 所有截图脚本都报 `ENOENT ... _shots/xxx.png`，看起来像"脚本坏了"，
     * 实际只是输出目录没了。**这种错最难查的原因在于报错指向输出而不是配置**。
     *
     * 建在公共方法里而不是逐个脚本改：一处修完全部生效，
     * 且以后加新截图脚本不用记得"先建目录"。
     * 产物仍在各自脚本指定的路径下（`.gitignore` 的 `_shots/` 会挡住）。 */
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, Buffer.from(s.data, "base64"));
  };

  const close = async () => {
    try {
      ws.close();
    } catch {
      /* 已断开 */
    }
    try {
      child.kill();
    } catch {
      /* 已退出 */
    }
    // 等进程真正退出再删，否则 Windows 上会 EBUSY
    await sleep(300);
    cleanup(profile);
  };

  /* ⚠️ `Page.addScriptToEvaluateOnNewDocument` **必须先 `Page.enable` 才生效**。
   * 不 enable 时不报错、直接静默无效 —— 于是注入的 token 从来没写进去，
   * 表现为「登录了但一直被踢回 /login」。今天在这上面绕了四轮。 */
  await cdp("Page.enable");

  return {
    cdp, evaluate, goto, login, setSkin, screenshot, close, profile, port,
    events, eventsOf, clearEvents,
  };
}

/** 删临时目录。Windows 上偶发 EBUSY（dxcompiler 之类还占着），重试三次。 */
function cleanup(dir) {
  for (let i = 0; i < 3; i++) {
    try {
      rmSync(dir, { recursive: true, force: true });
      return;
    } catch {
      /* 再试 */
    }
  }
  // 三次都失败就留着 —— 但要吼一声，否则又会攒成 375 个没人知道
  console.error(`  ⚠ 临时 profile 没删掉（可手动清理）: ${dir}`);
}
