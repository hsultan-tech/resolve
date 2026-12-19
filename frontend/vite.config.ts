import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// The browser only ever talks to this dev server. Requests to /api/* are
// forwarded to the Resolve API with the /api prefix removed, so the API needs
// no CORS configuration.
//
// The API address comes from the RESOLVE_API environment variable (or a .env
// file), default http://127.0.0.1:8000 — the port `python -m resolve.serve` uses.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "RESOLVE_");
  const proxy = {
    "/api": {
      target: env.RESOLVE_API ?? "http://127.0.0.1:8000",
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/api/, ""),
    },
  };
  return {
    plugins: [react()],
    server: { port: 5173, strictPort: true, proxy },
    preview: { port: 5173, strictPort: true, proxy },
  };
});
