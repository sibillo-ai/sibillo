// The app's service worker (UX-001, ADR-0067): it caches only the app's own files and never the API, shows
// notifications, which carry no content, with a fixed text for each kind (UX-004, ADR-0101), and receives
// shares from other apps (UX-006, ADR-0102).
import { notificationLanguage } from "../notificationLanguage";
import { notificationOf, notificationText } from "../notifications";
import { keepShare, shareOf } from "../share";
import { type AppFile, answerOf, keepFiles, removeEarlierFiles } from "./files";

declare const self: ServiceWorkerGlobalScope;
// The app's files, as JSON, and a hash of them all, which the build writes here (scripts/serviceWorker.mjs).
declare const __APP_FILES__: string;
declare const __APP_VERSION__: string;

// A share from another app: kept on the device, and offered by the app as a new chat. Only a navigation, as
// the share sheet makes, so that no script leaves a share behind without opening the app. Nothing is sent.
self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "POST" || request.mode !== "navigate" || url.origin !== self.location.origin || url.pathname !== "/share") return;
  event.respondWith(
    (async () => {
      try {
        await keepShare(shareOf(await request.formData(), Date.now()));
      } catch {
        // Too large to keep, or unreadable: the app says that nothing arrived.
      }
      return Response.redirect(new URL("/?shared=1", self.location.origin).href, 303);
    })(),
  );
});

const appFiles = JSON.parse(__APP_FILES__) as AppFile[];
const files = new Set(appFiles.map((file) => file.url));
self.addEventListener("fetch", (event) => {
  const answer = answerOf(event.request, __APP_VERSION__, files, self.location.origin);
  if (answer !== undefined) event.respondWith(answer);
});

// A new version takes over at once (UX-040, ADR-0112), once it holds all of its files.
self.addEventListener("install", (event) => {
  event.waitUntil(keepFiles(appFiles, __APP_VERSION__));
  void self.skipWaiting();
});
self.addEventListener("activate", (event) => {
  event.waitUntil(Promise.all([removeEarlierFiles(__APP_VERSION__), self.clients.claim()]));
});

self.addEventListener("push", (event) => {
  let payload: unknown;
  try {
    payload = event.data?.json();
  } catch {
    return;
  }
  const notification = notificationOf(payload);
  if (notification === undefined) return;
  event.waitUntil(
    (async () => {
      // In the interface language, which the app keeps for its service worker (I18N-004, ADR-0135).
      const text = notificationText(notification.kind, await notificationLanguage());
      await self.registration.showNotification(text.title, {
        body: text.body,
        tag: notification.tag,
        icon: "/icon-192.png",
        badge: "/icon-192.png",
        data: { url: notification.url },
      });
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data: unknown = event.notification.data;
  const path = typeof data === "object" && data !== null ? (data as { url?: unknown }).url : undefined;
  // Only a path of the app, as the service worker itself wrote it.
  if (typeof path !== "string" || !path.startsWith("/c/")) return;
  const url = new URL(path, self.location.origin).href;
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const open = windows.find((client) => new URL(client.url).origin === self.location.origin);
      if (open !== undefined) {
        await open.focus();
        await open.navigate(url);
        return;
      }
      await self.clients.openWindow(url);
    })(),
  );
});
