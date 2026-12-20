import { createApp } from "vue";
import { createPinia } from "pinia";
import { createRouter, createWebHistory } from "vue-router";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import "./style.css";
import App from "./App.vue";
const routes = [
  { path: "/", redirect: "/review" },
  { path: "/review", component: () => import("./Queue.vue") },
  { path: "/review/:id", component: () => import("./Workspace.vue") },
  ...["rag", "ontology"].map((name) => ({
    path: "/" + name,
    component: () => import("./Reserved.vue"),
  })),
];
createApp(App)
  .use(createPinia())
  .use(createRouter({ history: createWebHistory(), routes }))
  .use(ElementPlus, { locale: zhCn })
  .mount("#app");
