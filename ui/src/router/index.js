import { createRouter, createWebHashHistory } from "vue-router";

/**
 * 用 hash 模式：界面既可能由内核托管（http://127.0.0.1:<port>/），
 * 也可能以 file:// 直接打开，hash 是两种情况下都成立的路由方案。
 *
 * 五个页面：主页（发射台）/ 媒体库 / 主页清单 / 下载记录 / 设置。
 * 「主页档案」已合并进主页清单，日志并入设置的诊断区。
 *
 * 媒体库是 P8 从主页那面「刚刚下好」的封面带上独立出来的：那面带子只能显示
 * 最近 20 条，而"我刚下了一堆东西、想翻翻看"是个真实的浏览动作 —— 它需要
 * 分页、需要按类型收窄、需要在全屏下真的铺开。
 */
const routes = [
  {
    path: "/",
    name: "home",
    component: () => import("../views/HomeView.vue"),
    meta: { title: "主页", view: "home" },
  },
  {
    path: "/media",
    name: "media",
    component: () => import("../views/MediaView.vue"),
    meta: { title: "媒体库", view: "media" },
  },
  {
    path: "/authors",
    name: "authors",
    component: () => import("../views/AuthorListView.vue"),
    meta: { title: "主页清单", view: "authors" },
  },
  {
    path: "/records",
    name: "records",
    component: () => import("../views/RecordsView.vue"),
    meta: { title: "下载记录", view: "records" },
  },
  {
    path: "/settings",
    name: "settings",
    component: () => import("../views/SettingsView.vue"),
    meta: { title: "设置", view: "settings" },
  },
  { path: "/:pathMatch(.*)*", redirect: "/" },
];

const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

export const NAV_ITEMS = routes
  .filter((route) => route.meta?.view)
  .map((route) => ({ key: route.meta.view, label: route.meta.title, path: route.path }));

export default router;
