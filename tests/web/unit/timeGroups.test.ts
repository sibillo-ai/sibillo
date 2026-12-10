// The headings of the conversation list by when each entry's most recent message was, in the user's time zone:
// today, yesterday, the previous 7 days, the previous 30 days, then each earlier month (CNV-008, I18N-006).
import { describe, expect, it } from "vitest";

import i18n from "../../../src/web/src/i18n";
import { byTime, timeGroupOf, timeGroupTitle } from "../../../src/web/src/timeGroups";

const t = i18n.getFixedT("en");
// Local times, so that the tests hold in any time zone they run in.
const now = new Date(2026, 11, 10, 9, 30);
const at = (month: number, day: number, hour = 12) => new Date(2026, month, day, hour);

describe("timeGroupOf", () => {
  it("counts calendar days, not hours", () => {
    expect(timeGroupOf(at(11, 10, 0), now)).toBe("today");
    expect(timeGroupOf(at(11, 9, 23), now)).toBe("yesterday");
    expect(timeGroupOf(at(11, 9, 0), now)).toBe("yesterday");
  });

  it("puts the previous 7 days, then the previous 30, before the months", () => {
    expect(timeGroupOf(at(11, 8), now)).toBe("week");
    expect(timeGroupOf(at(11, 3), now)).toBe("week");
    expect(timeGroupOf(at(11, 2), now)).toBe("month");
    expect(timeGroupOf(at(10, 10), now)).toBe("month");
    expect(timeGroupOf(at(10, 9), now)).toBe("2026-11");
    expect(timeGroupOf(new Date(2025, 0, 31), now)).toBe("2025-01");
  });

  it("counts a time ahead of the clock as today", () => {
    expect(timeGroupOf(at(11, 11), now)).toBe("today");
  });
});

describe("byTime", () => {
  it("keeps the order of the list and shows no empty heading", () => {
    const entries = [
      { id: "a", at: at(11, 10).toISOString() },
      { id: "b", at: at(11, 10, 8).toISOString() },
      { id: "c", at: at(11, 5).toISOString() },
      { id: "d", at: new Date(2026, 6, 4).toISOString() },
    ];
    expect(byTime(entries, (entry) => entry.at, now).map(({ group, entries: items }) => [group, items.map((item) => item.id)])).toEqual([
      ["today", ["a", "b"]],
      ["week", ["c"]],
      ["2026-07", ["d"]],
    ]);
  });

  it("makes no heading of an empty list", () => {
    expect(byTime([], () => now.toISOString(), now)).toEqual([]);
  });
});

describe("timeGroupTitle", () => {
  it("names the recent headings in words and a month by the platform", () => {
    expect(timeGroupTitle(t, "en", "today")).toBe("Today");
    expect(timeGroupTitle(t, "en", "yesterday")).toBe("Yesterday");
    expect(timeGroupTitle(t, "en", "week")).toBe("Previous 7 days");
    expect(timeGroupTitle(t, "en", "month")).toBe("Previous 30 days");
    expect(timeGroupTitle(t, "en", "2025-03")).toBe("March 2025");
    expect(timeGroupTitle(t, "it", "2025-03")).toBe("marzo 2025");
  });
});
