import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import Components from "unplugin-vue-components/vite";
import { ElementPlusResolver } from "unplugin-vue-components/resolvers";
import { defineConfig } from "vite";

// 开发环境通过代理访问后端，避免 CORS 配置分叉；
// 生产环境由 nginx 承担同样的转发职责（见 frontend/nginx.conf）。
const BACKEND_TARGET = process.env.VITE_BACKEND_TARGET ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [
    vue(),
    /**
     * Element Plus 按需引入（2026-11-22 S2-1）。
     *
     * 改造前是 `app.use(ElementPlus)` 全量注册 + `import "element-plus/dist/index.css"`，
     * 主 chunk 1098 KB。改为按需后组件与样式都只打包用到的部分，主 chunk 218 KB。
     *
     * 这一个插件负责两件事：
     * - 模板里的 `<el-xxx>`（30+ 种组件）
     * - 模板里的 `v-loading` 指令（38 处）—— 指令同样走 resolver，漏配的话
     *   生产构建无告警、遮罩永不出现，只能靠「慢网络下点一次查询」验出来
     *
     * **为什么不装 unplugin-auto-import**：它只对「没写 import 的标识符」生效，
     * 而项目里 453 处 `ElMessage` / 34 处 `ElMessageBox` 全部是显式 import，
     * 装了也一次都不触发 —— 配置里挂一个不生效的插件，下一个人会误以为
     * script 层也走了自动导入。显式 import 的代价只是 main.ts 里那两条样式
     * （见 main.ts 注释），换来的是「读代码就知道依赖从哪来」。
     *
     * `dts: false`：项目 tsconfig 已有 `element-plus/global` 提供模板类型，
     * 不需要再生成 components.d.ts 进仓库。
     */
    Components({ resolvers: [ElementPlusResolver()], dts: false }),
  ],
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
