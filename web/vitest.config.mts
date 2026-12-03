import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const webRoot = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  resolve: {
    alias: {
      "@marktext/muya/styles.css": path.resolve(
        webRoot,
        "vendor/marktext-muya/styles.css",
      ),
      "@marktext/muya": path.resolve(
        webRoot,
        "vendor/marktext-muya/index.ts",
      ),
      "@": webRoot,
    },
  },
  test: {
    environment: "jsdom",
    environmentOptions: {
      jsdom: { url: "http://localhost/" },
    },
    css: false,
    server: {
      deps: {
        inline: [/@marktext\/file-icons/, /katex/],
      },
    },
    setupFiles: ["./tests/setup/rendered.ts"],
    include: ["tests/**/*.spec.ts", "tests/**/*.spec.tsx"],
    clearMocks: true,
    restoreMocks: true,
  },
});
