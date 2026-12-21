import { globSync } from "node:fs";
import { viteStaticCopy } from "vite-plugin-static-copy";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import Components from "unplugin-vue-components/vite";
import { ElementPlusResolver } from "unplugin-vue-components/resolvers";
export default defineConfig({
  // Pre-bundle resolver imports so entering a lazy route does not reload the app.
  optimizeDeps: {
    include: [
      "element-plus/es",
      ...globSync("element-plus/es/components/*/style/css.mjs", {
        cwd: "node_modules",
      }).map((id) => id.replaceAll("\\", "/").slice(0, -4)),
    ],
  },
  plugins: [
    vue(),
    viteStaticCopy({
      targets: [
        ...["wasm", "iccs"].map((dest) => ({
          src: `node_modules/pdfjs-dist/${dest}/*`,
          dest,
          rename: { stripBase: true },
        })),
        {
          src: "node_modules/pdfjs-dist/cmaps/*",
          dest: "cmaps",
          rename: { stripBase: true },
        },
        {
          src: "node_modules/pdfjs-dist/standard_fonts/*",
          dest: "standard_fonts",
          rename: { stripBase: true },
        },
      ],
    }),
    Components({ dts: false, dirs: [], resolvers: [ElementPlusResolver()] }),
  ],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/pdfjs-dist/") && id.endsWith("/pdf.mjs"))
            return "pdf";
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": "http://127.0.0.1:" + (process.env.WB_API_PORT || "8030") },
  },
});
