import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Local dev: the FastAPI app runs on :8000 (uvicorn app.main:app).
    proxy: { "/api": { target: "http://localhost:8000", changeOrigin: true } },
  },
});
