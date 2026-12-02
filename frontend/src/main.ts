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

import { migrateLegacyNotes, reportMigration } from "@/utils/notes";

const app = createApp(App);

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
