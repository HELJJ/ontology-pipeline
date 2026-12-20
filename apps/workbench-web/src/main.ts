import { createApp } from "vue";
import { createPinia } from "pinia";
import { createRouter, createWebHistory } from "vue-router";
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
  .mount("#app");
