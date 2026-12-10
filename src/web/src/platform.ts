// The browser and the operating system a user agent names: the web app reports them in its device status (DEV-006)
// and names its session by them, never by the whole user agent (DEV-008).
import type { TFunction } from "i18next";

/** Browsers that also call themselves Chrome or Safari come first, by the token they add. */
const BROWSERS: [RegExp, string][] = [
  [/Edg(?:A|iOS)?\/(\d+)/, "Edge"],
  [/OPR\/(\d+)/, "Opera"],
  [/SamsungBrowser\/(\d+)/, "Samsung Internet"],
  [/(?:Firefox|FxiOS)\/(\d+)/, "Firefox"],
  [/(?:Chrome|CriOS)\/(\d+)/, "Chrome"],
  [/Version\/(\d+).*Safari\//, "Safari"],
];

const SYSTEMS: [RegExp, string][] = [
  [/Android/, "Android"],
  [/iPhone|iPad|iPod/, "iOS"],
  [/Windows/, "Windows"],
  [/Mac OS X|Macintosh/, "macOS"],
  [/CrOS/, "ChromeOS"],
  [/Linux/, "Linux"],
];

export interface Platform {
  browser: string;
  version: string;
  os: string;
}

/** The browser, its major version and the operating system, or empty strings where the user agent says nothing known. */
export function platformOf(agent: string): Platform {
  let browser = "";
  let version = "";
  for (const [pattern, name] of BROWSERS) {
    const found = pattern.exec(agent);
    if (found) {
      browser = name;
      version = found[1] ?? "";
      break;
    }
  }
  const os = SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1] ?? "";
  return { browser, version, os };
}

/** The name of a new session of the web app: the browser on the operating system, in the interface language. */
export function sessionName(t: TFunction, agent: string): string {
  const { browser, os } = platformOf(agent);
  if (browser && os) return t("devices.browserOn", { browser, os });
  return browser || os || t("devices.someBrowser");
}
