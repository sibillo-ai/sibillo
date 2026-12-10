// The browser and the operating system a user agent names: what the web app reports in its device status, and the
// readable name of its session, never the whole user agent (DEV-008, DEV-006).
import { describe, expect, it } from "vitest";

import i18n from "../../../src/web/src/i18n";
import { platformOf, sessionName } from "../../../src/web/src/platform";

const t = i18n.getFixedT("en");

const LINUX_CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36";
const HEADLESS = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.8078.4 Safari/537.36";
const WINDOWS_EDGE = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.2849.68";
const ANDROID_CHROME = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Mobile Safari/537.36";
const IPHONE_SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1";
const MAC_FIREFOX = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.5; rv:140.0) Gecko/20100101 Firefox/140.0";
const OPERA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36 OPR/115.0.0.0";

describe("platformOf", () => {
  it("names the browser and its version, and the operating system", () => {
    expect(platformOf(LINUX_CHROME)).toEqual({ browser: "Chrome", version: "156", os: "Linux" });
    expect(platformOf(HEADLESS)).toEqual({ browser: "Chrome", version: "156", os: "Linux" });
    expect(platformOf(ANDROID_CHROME)).toEqual({ browser: "Chrome", version: "155", os: "Android" });
    expect(platformOf(IPHONE_SAFARI)).toEqual({ browser: "Safari", version: "18", os: "iOS" });
    expect(platformOf(MAC_FIREFOX)).toEqual({ browser: "Firefox", version: "140", os: "macOS" });
  });

  it("names Edge and Opera, which also call themselves Chrome", () => {
    expect(platformOf(WINDOWS_EDGE)).toEqual({ browser: "Edge", version: "130", os: "Windows" });
    expect(platformOf(OPERA)).toEqual({ browser: "Opera", version: "115", os: "Windows" });
  });

  it("names nothing it does not know", () => {
    expect(platformOf("curl/8.11.1")).toEqual({ browser: "", version: "", os: "" });
  });
});

describe("sessionName", () => {
  it("is the browser on the operating system", () => {
    expect(sessionName(t, LINUX_CHROME)).toBe("Chrome on Linux");
    expect(sessionName(t, WINDOWS_EDGE)).toBe("Edge on Windows");
    expect(sessionName(t, IPHONE_SAFARI)).toBe("Safari on iOS");
  });

  it("is never the whole user agent", () => {
    expect(sessionName(t, "Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101")).toBe("Linux");
    expect(sessionName(t, "curl/8.11.1")).toBe("Browser");
  });
});
