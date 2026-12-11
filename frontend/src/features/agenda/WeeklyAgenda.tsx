import { useState } from "react";
import type { CalendarEvent } from "../events/types";
import { compareTaskPriority } from "../tasks/taskPriorityOrder";
import type { Task } from "../tasks/types";

interface WeeklyAgendaProps {
  tasks: Task[];
  events: CalendarEvent[];
  loading: boolean;
  error?: string;
  today?: string;
}

interface AgendaItem {
  id: string;
  type: "event" | "task";
  title: string;
  meta: string;
}

function localDateKey(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function dateInTimeZone(instant: string, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date(instant));
  const value = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

function eventDate(event: CalendarEvent): string | null {
  if (event.all_day) return event.start_date;
  if (!event.start_at) return null;
  return dateInTimeZone(event.start_at, event.time_zone);
}

function eventTime(event: CalendarEvent): string {
  if (event.all_day || !event.start_at) return "All day";
  return new Intl.DateTimeFormat(undefined, {
    timeZone: event.time_zone,
    hour: "numeric",
    minute: "2-digit",
  }).format(new Date(event.start_at));
}

function shiftDate(date: string, days: number): string {
  const value = new Date(`${date}T12:00:00`);
  value.setDate(value.getDate() + days);
  return localDateKey(value);
}

function rangeLabel(start: string, end: string): string {
  const format = new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
  const first = new Date(`${start}T12:00:00`);
  return start === end ? format.format(first) : format.formatRange(first, new Date(`${end}T12:00:00`));
}

function dayLabel(date: string, today: string): { weekday: string; date: string } {
  const value = new Date(`${date}T12:00:00`);
  return {
    weekday:
      date === today
        ? "Today"
        : new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(value),
    date: new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(
      value,
    ),
  };
}

function itemsForDay(
  date: string,
  today: string,
  tasks: Task[],
  events: CalendarEvent[],
): AgendaItem[] {
  const eventItems: AgendaItem[] = events
    .filter((event) => eventDate(event) === date)
    .sort((left, right) =>
      Number(right.all_day) - Number(left.all_day) ||
      (left.start_at ?? "").localeCompare(right.start_at ?? "") ||
      left.id - right.id,
    )
    .map((event) => ({
      id: `event-${event.id}`,
      type: "event",
      title: event.title,
      meta: `${eventTime(event)} · ${event.kind}${event.location ? ` · ${event.location}` : ""}`,
    }));
  const taskItems: AgendaItem[] = tasks
    .filter((task) => !task.is_completed && task.due_date === date)
    .sort(compareTaskPriority)
    .map((task) => ({
      id: `task-${task.id}`,
      type: "task",
      title: task.title,
      meta: `${date === today ? "Due today" : "Due"} · priority ${task.priority.score} · ${task.estimated_minutes} min`,
    }));
  return [...eventItems, ...taskItems];
}

export function WeeklyAgenda({
  tasks,
  events,
  loading,
  error = "",
  today = localDateKey(new Date()),
}: WeeklyAgendaProps) {
  const [view, setView] = useState<"day" | "week">("week");
  const [selectedStart, setSelectedStart] = useState<string | null>(null);
  const start = selectedStart ?? today;
  const span = view === "week" ? 7 : 1;
  const end = shiftDate(start, span - 1);
  const days = Array.from({ length: span }, (_, index) => {
    const date = shiftDate(start, index);
    return { date, items: itemsForDay(date, today, tasks, events) };
  });
  const itemCount = days.reduce((count, { items }) => count + items.length, 0);

  function move(direction: -1 | 1) {
    const target = shiftDate(start, direction * span);
    setSelectedStart(target === today ? null : target);
  }

  return (
    <section className="panel weekly-agenda" aria-labelledby="weekly-agenda-title">
      <div className="panel-heading">
        <div>
          <p className="eyebrow" aria-live="polite">{rangeLabel(start, end)}</p>
          <h2 id="weekly-agenda-title">{view === "week" ? "Weekly agenda" : "Daily agenda"}</h2>
        </div>
        <span className="count-badge" aria-label={`${itemCount} scheduled items`}>
          {itemCount}
        </span>
      </div>

      <div className="agenda-controls">
        <div role="group" aria-label="Agenda view">
          <button type="button" aria-pressed={view === "day"} onClick={() => setView("day")}>Day</button>
          <button type="button" aria-pressed={view === "week"} onClick={() => setView("week")}>Week</button>
        </div>
        <div role="group" aria-label="Agenda date navigation">
          <button type="button" onClick={() => move(-1)}>Previous {view}</button>
          <button type="button" onClick={() => setSelectedStart(null)}>Go to today</button>
          <button type="button" onClick={() => move(1)}>Next {view}</button>
        </div>
      </div>

      {error && <p className="agenda-error" role="alert">{error}</p>}
      {loading ? (
        <p className="empty" role="status">Building your local agenda…</p>
      ) : (
        <ol className={view === "day" ? "agenda-days agenda-single-day" : "agenda-days"} key={start}>
          {days.map(({ date, items }) => {
            const label = dayLabel(date, today);
            return (
              <li className={date === today ? "agenda-day agenda-today" : "agenda-day"} key={date}>
                <header>
                  <strong>{label.weekday}</strong>
                  <span>{label.date}</span>
                </header>
                {items.length === 0 ? (
                  <p className="agenda-open">Open</p>
                ) : (
                  <ul>
                    {items.map((item) => (
                      <li className={`agenda-item agenda-${item.type}`} key={item.id}>
                        <span>{item.type}</span>
                        <strong>{item.title}</strong>
                        <small>{item.meta}</small>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {!loading && !error && itemCount === 0 && (
        <p className="agenda-summary">Nothing is scheduled yet. Unallocated time is a valid plan.</p>
      )}
    </section>
  );
}
