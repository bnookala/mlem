import path from "path";
import { defineConfig } from "vite";

// mlem's sticky notes board on tldraw, built into the app's static folder twice: `board/` (the production build,
// which runs under a tldraw licence key) and `board-dev/` (`--mode development`, the development build tldraw's
// licence allows with no key, which only a preview copy of the app serves).
export default defineConfig(({ mode }) => {
  const isDevelopment = mode === "development";
  const folder = isDevelopment ? "board-dev" : "board";
  return {
    base: `/static/${folder}/`,
    define: {
      "process.env.NODE_ENV": JSON.stringify(isDevelopment ? "development" : "production"),
    },
    build: {
      outDir: path.resolve(__dirname, `../src/todo/static/${folder}`),
      emptyOutDir: true,
      minify: !isDevelopment,
      sourcemap: false,
      chunkSizeWarningLimit: 5000,
      reportCompressedSize: false,
      rollupOptions: {
        input: path.resolve(__dirname, "src/board.tsx"),
        output: {
          format: "es",
          entryFileNames: "board.js",
          chunkFileNames: "chunks/[name]-[hash].js",
          assetFileNames: (asset) =>
            (asset.names ?? []).some((name) => name.endsWith(".css")) ? "board.css" : "assets/[name]-[hash][extname]",
        },
      },
    },
  };
});
