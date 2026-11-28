import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    chunkSizeWarningLimit: 1200,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "vendor-three",
              test: /node_modules[\\/](three|@react-three|three-mesh-bvh|yuka|simplex-noise)/,
              priority: 20,
            },
            {
              name: "vendor-charts",
              test: /node_modules[\\/](echarts|zrender)/,
              priority: 18,
            },
            {
              name: "vendor-editor",
              test: /node_modules[\\/](@monaco-editor|monaco-editor)/,
              priority: 16,
            },
            {
              name: "vendor-ui",
              test: /node_modules[\\/](@radix-ui|@tanstack|lucide-react|motion|react|react-dom)/,
              priority: 14,
            },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:7420",
      "/ws": {
        target: "ws://127.0.0.1:7420",
        ws: true,
      },
    },
  },
});

