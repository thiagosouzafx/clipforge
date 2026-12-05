import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const backend = "http://127.0.0.1:8765";
const proxied = ["/api", "/clip-preview", "/fonts", "/samples", "/legacy", "/assets", "/media", "/final", "/gen", "/sfx", "/contact-sheets"];

// O build vai para assets/panel/ (commitável) e é servido pelo clipforge.review_panel em /.
export default defineConfig({
  root,
  base: "/panel/",
  plugins: [react(), tailwindcss()],
  build: { outDir: "../assets/panel", emptyOutDir: true, assetsDir: "static" },
  server: { port: 5173, proxy: Object.fromEntries(proxied.map((p) => [p, backend])) },
});
