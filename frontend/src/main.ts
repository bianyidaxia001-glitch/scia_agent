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

const app = createApp(App);

app.use(createPinia());
app.use(router);

app.mount("#app");
