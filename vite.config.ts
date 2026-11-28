import { defineConfig } from "vite";

export default defineConfig({
  root: "apps/web-shell",
  build: {
    outDir: "../core-server/src/discovery_core/web",
    emptyOutDir: true,
    sourcemap: false,
    manifest: "release-manifest.json",
  },
});
