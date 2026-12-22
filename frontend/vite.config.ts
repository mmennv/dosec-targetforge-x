import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// The dashboard talks to the FastAPI backend through the Vite dev proxy.
// Production deployments can serve the API same-origin or set VITE_API_BASE.
const localApi = "http://127.0.0.1:" + (process.env.TARGETFORGE_API_PORT || "8000");
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: localApi,
        changeOrigin: false,
      },
      "/health": {
        target: localApi,
        changeOrigin: false,
      },
    },
  },
  build: {
    sourcemap: false,
  },
});
