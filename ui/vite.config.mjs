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
        manualChunks: {
          vendor: ["vue", "vue-router"],
          naive: ["naive-ui"],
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
