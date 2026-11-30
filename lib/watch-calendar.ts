// Watch calendar: date-bound oversight notes (e.g. FOMC, expiry) surfaced via
// the alerts digest pending list. No new Telegram sends — digest covers it.
// Source: WATCH_CALENDAR_JSON env = JSON array of {label, fireAt ISO, windowMin}.

export type WatchCalendarEvent = { label: string; fireAt: string; windowMin: number };

/** Parse raw JSON into valid events; garbage → []. windowMin defaults to 60. */
export function parseWatchCalendar(raw?: string): WatchCalendarEvent[] {
  if (!raw) return [];
  try {
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return [];
    return arr.flatMap((e: any) => {
      if (!e || typeof e.label !== "string" || !e.label) return [];
      const t = new Date(e.fireAt ?? e.fire_at ?? "").getTime();
      if (!Number.isFinite(t)) return [];
      const w = e.windowMin ?? e.window_min ?? 60;
      const wn = Number(w);
      return [{
        label: e.label,
        fireAt: new Date(t).toISOString(),
        windowMin: Number.isFinite(wn) && wn > 0 ? wn : 60,
      }];
    });
  } catch {
    return [];
  }
}

/** Pure: events firing at `now` (fireAt <= now <= fireAt + windowMin). */
export function firingEvents(now: Date, events: WatchCalendarEvent[]): WatchCalendarEvent[] {
  const t = now.getTime();
  if (!Number.isFinite(t) || !Array.isArray(events)) return [];
  return events.filter((e) => {
    const f = new Date(e.fireAt).getTime();
    if (!Number.isFinite(f)) return false;
    const wMs = Number(e.windowMin) * 60_000;
    return t >= f && t <= f + wMs;
  });
}

/** Pure: true when any event is firing at `now`. */
export function isFiring(now: Date, events: WatchCalendarEvent[]): boolean {
  return firingEvents(now, events).length > 0;
}

/** Env-wired: firing subset of WATCH_CALENDAR_JSON at `now`. Never throws. */
export function getFiringCalendar(now = new Date()): WatchCalendarEvent[] {
  try {
    return firingEvents(now, parseWatchCalendar(process.env.WATCH_CALENDAR_JSON));
  } catch {
    return [];
  }
}
