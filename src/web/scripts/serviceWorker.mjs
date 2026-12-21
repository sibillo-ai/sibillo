// Builds the app's service worker, with the list of the app's files in it (UX-001, ADR-0166).
import { createHash } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { join, relative, sep } from "node:path";

import { build } from "vite";

const FILE = "sw.js";
const KEPT = /\.(?:js|css|html|svg|png|woff2|webmanifest)$/;

/**
 * Every file of the build that the service worker keeps, in the same order whatever the file system's: its path
 * and a hash of its content.
 */
async function appFiles(folder) {
  const entries = await readdir(folder, { recursive: true, withFileTypes: true });
  const paths = entries
    .filter((entry) => entry.isFile() && KEPT.test(entry.name))
    .map((entry) => join(entry.parentPath, entry.name))
    .sort();
  const files = await Promise.all(
    paths.map(async (path) => ({
      url: `/${relative(folder, path).split(sep).join("/")}`,
      revision: createHash("sha256").update(await readFile(path)).digest("hex").slice(0, 16),
    })),
  );
  return files.filter((file) => file.url !== `/${FILE}`);
}

export function serviceWorker() {
  let root = "";
  let out = "";
  return {
    name: "sibillo-service-worker",
    apply: "build",
    configResolved(config) {
      root = config.root;
      out = join(config.root, config.build.outDir);
    },
    // Last, once the app's files and those of `public/` are written.
    closeBundle: {
      order: "post",
      sequential: true,
      async handler() {
        const files = await appFiles(out);
        const version = createHash("sha256").update(JSON.stringify(files)).digest("hex").slice(0, 16);
        await build({
          configFile: false,
          root,
          publicDir: false,
          logLevel: "warn",
          define: {
            __APP_FILES__: JSON.stringify(JSON.stringify(files.map(({ url }) => ({ url })))),
            __APP_VERSION__: JSON.stringify(version),
          },
          build: {
            outDir: out,
            emptyOutDir: false,
            sourcemap: false,
            modulePreload: false,
            rolldownOptions: { input: join(root, "src/sw/sw.ts"), output: { format: "iife", entryFileNames: FILE } },
          },
        });
      },
    },
  };
}
