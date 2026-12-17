import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Production: FastAPI serves dist/ and /api on one port (9350). Dev: `npm run dev` proxies /api.
export default defineConfig({
  plugins: [react()],
  server: { port: 5350, strictPort: true, proxy: { "/api": process.env.HX_API_URL ?? "http://127.0.0.1:9350" } },
});
