import { defineConfig } from "vite";
const api = "http://127.0.0.1:8001";
export default defineConfig({
  server: {
    proxy: {
      "/api": {
        target: api,
        rewrite: (path) => path.slice(4),
      },
      "/docs": api,
      "/openapi.json": api,
    },
  },
});
