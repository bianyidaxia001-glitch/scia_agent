import { createPinia } from "pinia";
import { createApp } from "vue";

import App from "./App.vue";
import router from "./router";

/**
 * Element Plus 按需引入（2026-11-22 S2-1）。
 *
 * 原来这里是 `app.use(ElementPlus)` + `import "element-plus/dist/index.css"`，
 * 把整库组件和整份样式都打进主 chunk（实测 1098 KB）。
 * 现在组件与样式由 unplugin 按需注入（见 vite.config.ts），入口只保留两件事：
 *
 * 1. 两条**函数式组件**的样式：ElMessage / ElMessageBox 是 `import` 进来直接调用的，
 *    不经过模板解析，所以 unplugin 的 resolver 管不到它们 —— 必须显式引入样式。
 *    漏了这两条的表现是「消息能弹出来但没有样式」（白底黑字贴在左上角）。
 * 2. 语言包在 App.vue 的 el-config-provider 上挂载。
 */
import "element-plus/es/components/message/style/css";
import "element-plus/es/components/message-box/style/css";

import "./styles/main.css";
/* v2 设计系统（2026-12-02）。必须排在 main.css 之后 ——
 * 它靠「后加载 + 更高特异性」覆盖旧壳的样式；放在前面会被 main.css 盖掉。
 *
 * 三个文件的顺序不能换：
 *   tokens.css       ← 定义 v2 的墨/纸/字号等原始值
 *   legacy-bridge.css ← 把旧 --scia-* / --el-* 重映射到 v2（引用 tokens 的变量）
 *   layout.css       ← 具体的组件与页面规则（引用上面两者的变量）
 * 桥接层必须在 tokens 之后（要用它的变量），在 layout 之前（layout 可能细化某些值）。 */
import "./styles/v2/tokens.css";
import "./styles/v2/legacy-bridge.css";
import "./styles/v2/layout.css";
/* 轴—面骨架（2026-12-02）：页面级布局的唯一来源。
   排在 layout.css 之后，因为它要在组件规则之上重排页面容器。 */
import "./styles/v2/axis.css";

/* ⚠️ 皮肤层**必须排在最后**（2026-12-07）。
 *
 * 它要在 legacy-bridge.css 之后 —— bridge 会把 `--scia-primary` 重新指向
 * `--ink-900`，皮肤层若排在前面，写的值会被它盖回去，表现为「改了没反应」。
 * 详见 styles/skin/blue.css 的头部说明。
 *
 * 这一层是「能整体摘掉」的：删掉这行 import 就回到 v2 稿纸，
 * 且 data-skin 属性与双口径闸门都不影响它。 */
import "./styles/skin/blue.css";

/**
 * 皮肤开关（2026-12-07 S0）。
 *
 * 挂在 `<html data-skin="...">` 上，`styles/skin/blue.css` 的所有规则都以
 * `[data-skin="blue"]` 为前缀 —— 所以改这一个属性就能整站切换。
 *
 * ## 为什么读 localStorage
 *
 * 换皮肤期间需要频繁前后对比。有了这个，打开控制台执行
 * `localStorage.setItem("scia_skin","paper"); location.reload()`
 * 就能回到 v2，不用改代码、不用重新构建。
 *
 * ## 为什么默认 blue 而不是 paper
 *
 * 当前在做的方向是 blue。默认值错了会表现成「PR 合并后线上突然变回旧皮肤」，
 * 而那时没人记得还有这个开关。
 *
 * ## 为什么放在 import 之后、mount 之前
 *
 * 样式规则以属性为前缀，属性必须在首屏渲染前就位，否则会有一帧闪回 v2。
 * import 是静态提升的（浏览器先加载 CSS），所以这段运行时赋值虽然写在后面，
 * 执行时机仍在 mount 之前 —— 那一帧不会出现。
 */
const SKIN_KEYS = ["paper", "blue"] as const;
type SkinKey = (typeof SKIN_KEYS)[number];

function resolveSkin(): SkinKey {
  const saved = window.localStorage.getItem("scia_skin");
  if (saved !== null && (SKIN_KEYS as readonly string[]).includes(saved)) {
    return saved as SkinKey;
  }
  return "blue";
}

document.documentElement.dataset.skin = resolveSkin();

import { migrateLegacyNotes, reportMigration } from "@/utils/notes";

const app = createApp(App);

/**
 * 全局错误上报（B2-19，2026-12-04）。
 *
 * ## 为什么 App.vue 有 `onErrorCaptured` 还要这一条
 *
 * `onErrorCaptured` 只能兜住**后代组件**，而且必须能改渲染状态才能显示出错页。
 * 两类错误它接不到：
 *
 * 1. **根组件自己抛错**（App.vue 本身就是最外层，没人兜它）
 * 2. **异步回调里的错**（`setTimeout` / 事件监听器里抛的，Vue 不经过渲染树）
 *
 * 这一条兜住它们 —— 但它**改不了渲染状态**（拿不到组件实例），
 * 只能上报。所以两处都要有：一处负责「显示」，一处负责「不漏」。
 *
 * ## 为什么上报要带 route 与组件名
 *
 * 只记 `console.error(error)` 的话，日志里只有一句
 * `TypeError: Cannot read properties of undefined (reading 'map')` ——
 * 26 个页面里哪一页、哪个组件？等于没上报。
 * 这两条信息是「用户说白屏了 → 你能定位」的唯一桥梁。
 *
 * ## 为什么用 console 而不是接一个上报 SDK
 *
 * 演示环境没有上报服务（也不该为它加一个必挂的依赖）。
 * `console.error` 会进浏览器控制台、也会被 `LOG` 收集脚本读到。
 * 将来接 Sentry 之类只需改这一个函数体。
 */
app.config.errorHandler = (error, instance, info) => {
  const typed = instance as { type?: { name?: string; __name?: string } } | null;
  const component = typed?.type?.name ?? typed?.type?.__name ?? "未知组件";
  console.error(
    `[全局错误] route=${router.currentRoute.value.fullPath} component=${component} info=${info}`,
    error,
  );
};

/** 兜住未处理的 Promise rejection。**不阻止默认行为** —— 否则控制台看不到原始报错。 */
window.addEventListener("unhandledrejection", (event) => {
  console.error(
    `[未处理的 Promise 拒绝] route=${router.currentRoute.value.fullPath}`,
    event.reason,
  );
});

app.use(createPinia());
app.use(router);

app.mount("#app");

/* 旧版摘录迁移（2026-12-02）。
 *
 * 摘录原先只存 localStorage，换浏览器/清缓存就全丢。改走后端之后，
 * 老用户机器上还留着那份数据 —— 这里把它推到账号下，推完清本地。
 *
 * 三个刻意选择：
 * 1. **不 await**：迁移是后台动作，不能拖慢首屏；失败也不该挡住页面
 * 2. **放在 mount 之后**：迁移结果要用 ElMessage 提示，需要 DOM 已挂载
 * 3. **只跑一次**：成功后在 localStorage 写标记；有失败条目则保留待下次重试
 *
 * 未登录时不跑 —— 没有账号可归属，接口会 401，白跑一遍还刷错误日志。
 */
if (window.localStorage.getItem("scia_access_token") !== null) {
  void migrateLegacyNotes().then(reportMigration);
}
