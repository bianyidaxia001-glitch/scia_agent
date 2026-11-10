import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

// 开发环境通过代理访问后端，避免 CORS 配置分叉；
// 生产环境由 nginx 承担同样的转发职责（见 frontend/nginx.conf）。
const BACKEND_TARGET = process.env.VITE_BACKEND_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": { target: BACKEND_TARGET, changeOrigin: true },
      "/healthz": { target: BACKEND_TARGET, changeOrigin: true },
      "/readyz": { target: BACKEND_TARGET, changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    // 阈值回到默认 500KB：让超限告警真实可见，而不是靠抬阈值掩盖。
    chunkSizeWarningLimit: 500,
    rollupOptions: {
      output: {
        /**
         * 分包策略（经实测调整后的结论）。
         *
         * 只把 echarts 单独拆出，其余交给 Vite 默认：
         *
         * - echarts 本来就是按需 dynamic import 的独立 chunk（约 620KB / gzip 213KB），
         *   显式命名便于长期缓存；
         * - **不拆 element-plus**：实测把它单独成块后，总体积从 1746KB 涨到约 1900KB。
         *   原因是 rollup 的 manualChunks 粒度太粗，跨 chunk 共享的模块（@vue/shared 等）
         *   会被复制进多个包。对这个规模的项目，收益（缓存）不抵代价（首屏更大）。
         */
        manualChunks: (id: string) => {
          if (id.includes("node_modules") && (id.includes("echarts") || id.includes("zrender"))) {
            return "vendor-echarts";
          }
          return undefined;
        },
      },
    },
  },
});
