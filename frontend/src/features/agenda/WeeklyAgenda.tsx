import { useState } from "react";
import { eventStartTime } from "../events/eventTiming";
import type { CalendarEvent } from "../events/types";
import { compareTaskPriority } from "../tasks/taskPriorityOrder";
import type { Task } from "../tasks/types";
import { MonthCalendar } from "./MonthCalendar";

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

function dateInTimeZone(instant: Date, timeZone: string): string {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(instant);
  const value = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

function eventDates(event: CalendarEvent): { first: string; last: string } | null {
  if (event.all_day) {
    if (!event.start_date) return null;
    return {
      first: event.start_date,
      last: event.end_date ? shiftDate(event.end_date, -1) : event.start_date,
    };
  }
  if (!event.start_at) return null;
  const first = dateInTimeZone(new Date(event.start_at), event.time_zone);
  const last = event.end_at
    ? dateInTimeZone(new Date(Date.parse(event.end_at) - 1), event.time_zone)
    : first;
  return { first, last };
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

function monthStart(date: string, offset = 0): string {
  const value = new Date(`${date}T12:00:00`);
  value.setMonth(value.getMonth() + offset, 1);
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

function agendaDays(
  start: string,
  span: number,
  today: string,
  tasks: Task[],
  events: CalendarEvent[],
) {
  const datedEvents = [...events].sort((left, right) =>
    Number(right.all_day) - Number(left.all_day) ||
    eventStartTime(left) - eventStartTime(right) ||
    left.id - right.id,
  ).flatMap((event) => {
    const dates = eventDates(event);
    return dates ? [{ event, dates, time: eventTime(event) }] : [];
  });
  const openTasks = tasks.filter((task) => !task.is_completed).sort(compareTaskPriority);

  return Array.from({ length: span }, (_, index) => {
    const date = shiftDate(start, index);
    const items: AgendaItem[] = [];
    for (const { event, dates, time } of datedEvents) {
      if (date < dates.first || date > dates.last) continue;
      const timing = event.all_day || date === dates.first ? time : "Continues";
      items.push({
        id: `event-${event.id}`,
        type: "event",
        title: event.title,
        meta: `${timing} · ${event.kind}${event.location ? ` · ${event.location}` : ""}`,
      });
    }
    for (const task of openTasks) {
      if (task.due_date !== date) continue;
      items.push({
        id: `task-${task.id}`,
        type: "task",
        title: task.title,
        meta: `${date === today ? "Due today" : "Due"} · priority ${task.priority.score} · ${task.estimated_minutes} min`,
      });
    }
    return { date, items };
  });
}

export function WeeklyAgenda({
  tasks,
  events,
  loading,
  error = "",
  today = localDateKey(new Date()),
}: WeeklyAgendaProps) {
  const [view, setView] = useState<"day" | "week" | "month">("week");
  const [selectedStart, setSelectedStart] = useState<string | null>(null);
  const selected = selectedStart ?? today;
  const start = view === "month" ? monthStart(selected) : selected;
  const span = view === "month"
    ? new Date(`${shiftDate(monthStart(start, 1), -1)}T12:00:00`).getDate()
    : view === "week" ? 7 : 1;
  const end = shiftDate(start, span - 1);
  const days = agendaDays(start, span, today, tasks, events);
  const itemCount = new Set(days.flatMap(({ items }) => items.map(({ id }) => id))).size;
  const monthLabel = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" })
    .format(new Date(`${start}T12:00:00`));
  const visibleDays = view === "month" ? days.filter(({ date }) => date === selected) : days;

  function move(direction: -1 | 1) {
    setSelectedStart(view === "month" ? monthStart(start, direction) : shiftDate(start, direction * span));
  }

  return (
    <section className="panel weekly-agenda" aria-labelledby="weekly-agenda-title">
      <div className="panel-heading">
        <div>
          <p className="eyebrow" aria-live="polite">
            {view === "month" ? monthLabel : rangeLabel(start, end)}
          </p>
          <h2 id="weekly-agenda-title">
            {view === "month" ? "Monthly calendar" : view === "week" ? "Weekly agenda" : "Daily agenda"}
          </h2>
        </div>
        <span className="count-badge" aria-label={`${itemCount} scheduled items`}>
          {itemCount}
        </span>
      </div>

      <div className="agenda-controls">
        <div role="group" aria-label="Agenda view">
          <button type="button" aria-pressed={view === "day"} onClick={() => setView("day")}>Day</button>
          <button type="button" aria-pressed={view === "week"} onClick={() => setView("week")}>Week</button>
          <button type="button" aria-pressed={view === "month"} onClick={() => setView("month")}>Month</button>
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
        <>
          {view === "month" && (
            <MonthCalendar
              days={days}
              label={monthLabel}
              selected={selected}
              today={today}
              onSelect={setSelectedStart}
              onMove={(offset) => setSelectedStart(shiftDate(selected, offset))}
            />
          )}
          <ol
            className={view === "week" ? "agenda-days" : "agenda-days agenda-single-day"}
            aria-label={view === "month" ? "Selected day agenda" : undefined}
            key={start}
          >
            {visibleDays.map(({ date, items }) => {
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
        </>
      )}
      {!loading && !error && itemCount === 0 && (
        <p className="agenda-summary">Nothing is scheduled yet. Unallocated time is a valid plan.</p>
      )}
    </section>
  );
}
