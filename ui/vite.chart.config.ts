// The email renderer's chart script (src/chart/render.ts): one classic script
// with Vega and Vega-Lite inside, which exuvia/render.py loads into a blank
// page. Built after the app (`bun run build`), into exuvia/static/chart/.
import { defineConfig } from "vite";

export default defineConfig({
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: "../exuvia/static/chart",
    emptyOutDir: true,
    copyPublicDir: false,
    chunkSizeWarningLimit: 4000,
    lib: {
      entry: "src/chart/render.ts",
      formats: ["iife"],
      name: "exuviaChartRenderer",
      fileName: () => "chart.js",
    },
  },
});
