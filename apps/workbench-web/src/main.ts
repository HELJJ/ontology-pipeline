import { createApp } from "vue";
import { createPinia } from "pinia";
import { createRouter, createWebHistory } from "vue-router";
import "./style.css";
import App from "./App.vue";
const routes = [
  { path: "/", redirect: "/review" },
  {
    path: "/library",
    name: "library",
    component: () => import("./library/Library.vue"),
  },
  {
    path: "/tasks",
    name: "tasks",
    component: () => import("./tasks/Tasks.vue"),
  },
  {
    path: "/library/:documentId/versions/:digest?",
    name: "versions",
    component: () => import("./versions/Versions.vue"),
  },
  { path: "/review", component: () => import("./Queue.vue") },
  { path: "/review/:id", component: () => import("./Workspace.vue") },
  { path: "/ontology", component: () => import("./ontology/Studio.vue") },
  { path: "/rag", component: () => import("./ontology/Studio.vue") },
];
createApp(App)
  .use(createPinia())
  .use(createRouter({ history: createWebHistory(), routes }))
  .mount("#app");
