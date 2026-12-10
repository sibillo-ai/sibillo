// The headings of the conversation list by when each entry's most recent message was, in the user's time zone
// (CNV-008): today, yesterday, the previous 7 days, the previous 30 days, then each earlier month, named by the
// platform in the interface language (I18N-006).
import type { TFunction } from "i18next";

/** A heading: a recent one, or an earlier month as `YYYY-MM`. */
export type TimeGroup = "today" | "yesterday" | "week" | "month" | `${number}-${string}`;

const DAY = 24 * 60 * 60 * 1000;

/** Local midnight of a time's day. */
function midnight(time: Date): number {
  return new Date(time.getFullYear(), time.getMonth(), time.getDate()).getTime();
}

/** The heading of a time: by calendar days in the device's time zone, so that last evening is yesterday. */
export function timeGroupOf(at: Date, now: Date): TimeGroup {
  // Rounded, since a day that changes to or from summer time is an hour longer or shorter.
  const days = Math.round((midnight(now) - midnight(at)) / DAY);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days <= 7) return "week";
  if (days <= 30) return "month";
  return `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}`;
}

/** The entries under their headings, in the order of the list; no heading is empty. */
export function byTime<T>(entries: T[], when: (entry: T) => string, now: Date): { group: TimeGroup; entries: T[] }[] {
  const groups = new Map<TimeGroup, T[]>();
  for (const entry of entries) {
    const group = timeGroupOf(new Date(when(entry)), now);
    const items = groups.get(group);
    if (items) items.push(entry);
    else groups.set(group, [entry]);
  }
  return [...groups].map(([group, items]) => ({ group, entries: items }));
}

/** A heading's words: the recent ones translated, a month as the platform names it. */
export function timeGroupTitle(t: TFunction, language: string, group: TimeGroup): string {
  if (group === "today" || group === "yesterday" || group === "week" || group === "month") return t(`shell.when.${group}`);
  const [year, month] = group.split("-").map(Number);
  return new Intl.DateTimeFormat(language, { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, 1)));
}
