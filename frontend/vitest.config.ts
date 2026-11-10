import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";

/**
 * 前端测试配置。
 *
 * 只跑纯逻辑与轻量组件，不跑浏览器端 E2E——这里的目的是把「最容易静默出错、
 * 又最难手工复现」的几处逻辑钉死（SSE 分片解析、数字滚动边界、下载工具），
 * 而不是追求覆盖率数字。
 */
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.spec.ts"],
    // 测试里不需要真实网络：所有用例要么是纯函数，要么显式注入桩
    globals: false,
  },
});
