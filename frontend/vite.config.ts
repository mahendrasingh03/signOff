import { defineConfig } from "vite";

// JSX is compiled with React's automatic runtime, as set in tsconfig.json.
export default defineConfig({
  server: { port: 3000, proxy: { "/api": "http://localhost:8000" } },
  build: { sourcemap: true },
});
