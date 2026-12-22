// The app's own files, kept by its service worker (UX-001, ADR-0067, ADR-0166): each version in a cache of its
// own, filled before the version takes over and deleted once a later one has.

/** A file of the build, by its path. */
export interface AppFile {
  url: string;
}

const PREFIX = "sibillo-app-";
// The caches of the versions whose service worker Workbox wrote.
const WORKBOX = "workbox-";
const INDEX = "/index.html";

/** Fetches every file of this version that is not kept yet. Files whose name holds their hash never change. */
export async function keepFiles(files: readonly AppFile[], version: string): Promise<void> {
  const earlier = (await caches.keys()).filter((name) => name.startsWith(PREFIX));
  const cache = await caches.open(PREFIX + version);
  const keep = async ({ url }: AppFile): Promise<void> => {
    if ((await cache.match(url)) !== undefined) return;
    const hashed = url.startsWith("/assets/");
    if (hashed) {
      for (const name of earlier) {
        const kept = await (await caches.open(name)).match(url);
        if (kept !== undefined) return cache.put(url, kept);
      }
    }
    const response = await fetch(url, { cache: hashed ? "default" : "reload" });
    if (!response.ok) throw new Error(`${url}: ${response.status}`);
    await cache.put(url, response);
  };
  // A few at a time, so that the app's own requests do not wait behind them.
  const waiting = [...files];
  await Promise.all(
    Array.from({ length: 6 }, async () => {
      for (let file = waiting.shift(); file !== undefined; file = waiting.shift()) await keep(file);
    }),
  );
}

/** Deletes the files of every other version, and no other cache of the app. */
export async function removeEarlierFiles(version: string): Promise<void> {
  const names = await caches.keys();
  const earlier = names.filter((name) => (name.startsWith(PREFIX) && name !== PREFIX + version) || name.startsWith(WORKBOX));
  await Promise.all(earlier.map((name) => caches.delete(name)));
}

/** The answer to a request for a file or a page of the app; nothing for any other, the API's included. */
export function answerOf(request: Request, version: string, files: ReadonlySet<string>, origin: string): Promise<Response> | undefined {
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== origin || url.pathname.startsWith("/v1/")) return undefined;
  const path = files.has(url.pathname) ? url.pathname : request.mode === "navigate" ? INDEX : undefined;
  if (path === undefined) return undefined;
  return (async () => {
    const kept = await (await caches.open(PREFIX + version)).match(path);
    // A browser short of space may have deleted the cache.
    return kept ?? fetch(request);
  })();
}
