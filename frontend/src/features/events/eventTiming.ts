import type { CalendarEvent } from "./types";

export function eventStartTime(event: CalendarEvent): number {
  const start = event.all_day ? `${event.start_date}T00:00:00` : event.start_at;
  const timestamp = Date.parse(start ?? "");
  return Number.isFinite(timestamp) ? timestamp : Infinity;
}

export function formatEventStart(event: CalendarEvent): string {
  if (event.all_day) return `${event.start_date} · all day`;

  const timestamp = eventStartTime(event);
  if (!Number.isFinite(timestamp)) return "Start time unavailable";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(timestamp);
}
