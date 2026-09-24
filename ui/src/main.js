import { createApp } from "vue";
import App from "./App.vue";
import router from "./router";
import { initTheme } from "./stores/session";
import "./styles/index.css";

// 主题要在挂载前落到 :root 上，否则首帧会先按默认色画一遍再跳色
initTheme();

createApp(App).use(router).mount("#app");
