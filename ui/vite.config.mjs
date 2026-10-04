import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";

// base 用相对路径：构建产物既可以由内核托管在 http://127.0.0.1:<port>/，
// 也能直接以 file:// 打开，不必再算前缀。
export default defineConfig({
  plugins: [vue(), tailwindcss()],
  base: "./",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    // Naive UI 是运行时 CSS-in-JS，单块超过 500KB 是正常的，调高阈值免得刷告警
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        // 只把 vue 运行时钉成一个稳定的 vendor 块。
        //
        // 这里**不再**把 naive-ui 整个列成 manualChunks：名单里的包会被无条件
        // 并进同一个 chunk 并挂在首屏，等于抵消掉各页面的按需导入与路由分包
        // （NDataTable / NDrawer / NPagination 其实只有记录页、清单页要用）。
        // 交给 Rollup 按引用关系自己切，重组件自然落到各自的路由里。
        manualChunks: {
          vendor: ["vue", "vue-router"],
        },
      },
    },
  },
  server: {
    port: 5173,
    strictPort: true,
    cors: true,
  },
});
