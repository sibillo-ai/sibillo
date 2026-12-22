// Writes the licenses of the packages the app is built from next to it: they ask to travel with every copy
// (REPO-015, ADR-0171).
import { existsSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";

const FILE = "third-party-licenses.txt";
const TEXTS = /^(?:licen[cs]e|copying|notice)(?:[.-].*)?$/i;
// Its base styles are in the app's own style sheet, and no module says so.
const STYLES = ["tailwindcss"];
const FOLDER = /^(.*[\\/]node_modules[\\/](?:@[^\\/]+[\\/])?[^\\/]+)[\\/]/;

const byName = (one, other) => (one < other ? -1 : one > other ? 1 : 0);

/** One package's part of the file; a package that says no license stops the build. */
async function notice(folder) {
  const about = JSON.parse(await readFile(join(folder, "package.json"), "utf8"));
  const names = (await readdir(folder)).filter((name) => TEXTS.test(name)).sort(byName);
  const texts = await Promise.all(names.map(async (name) => (await readFile(join(folder, name), "utf8")).trim()));
  if (typeof about.license !== "string") throw new Error(`${about.name} names no license in its package.json`);
  if (texts.length === 0) {
    // Its package leaves the text out: its author and its license, as it states them.
    const author = typeof about.author === "string" ? about.author : about.author?.name;
    if (!author) throw new Error(`${about.name} has neither a license file nor an author`);
    texts.push(`Copyright (c) ${author}\n\nLicensed under ${about.license}; its package holds no other text.`);
  }
  return { title: `${about.name} ${about.version} (${about.license})`, texts };
}

export function thirdPartyLicenses() {
  let root = "";
  return {
    name: "sibillo-third-party-licenses",
    apply: "build",
    configResolved(config) {
      root = config.root;
    },
    async generateBundle() {
      const { dependencies } = JSON.parse(await readFile(join(root, "package.json"), "utf8"));
      const folders = [...Object.keys(dependencies), ...STYLES].map((name) => join(root, "node_modules", name));
      for (const id of this.getModuleIds()) {
        const folder = FOLDER.exec(id)?.[1];
        if (folder && existsSync(join(folder, "package.json"))) folders.push(folder);
      }
      const notices = new Map();
      for (const { title, texts } of await Promise.all([...new Set(folders)].map(notice))) notices.set(title, texts);
      const parts = [...notices.keys()].sort(byName).map((title) => [title, ...notices.get(title)].join("\n\n"));
      const intro = "Sibillo's web app holds the packages below, each under its own license.";
      this.emitFile({ type: "asset", fileName: FILE, source: `${[intro, ...parts].join(`\n\n${"-".repeat(80)}\n\n`)}\n` });
    },
  };
}
