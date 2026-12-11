import { type KeyboardEvent, useLayoutEffect, useRef } from "react";

type MonthCalendarProps = {
  days: ReadonlyArray<{ date: string; items: ReadonlyArray<{ title: string }> }>;
  label: string;
  selected: string;
  today: string;
  onSelect: (date: string) => void;
  onMove: (days: number) => void;
};

const weekdayFormat = new Intl.DateTimeFormat(undefined, { weekday: "short" });
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "full" });
const weekdays = Array.from({ length: 7 }, (_, index) =>
  weekdayFormat.format(new Date(2026, 0, 4 + index, 12)),
);
const arrowOffsets: Readonly<Record<string, number>> = {
  ArrowLeft: -1,
  ArrowRight: 1,
  ArrowUp: -7,
  ArrowDown: 7,
};

export function MonthCalendar({ days, label, selected, today, onSelect, onMove }: MonthCalendarProps) {
  const selectedButton = useRef<HTMLButtonElement>(null);
  const focusAfterMove = useRef(false);
  useLayoutEffect(() => {
    if (!focusAfterMove.current) return;
    focusAfterMove.current = false;
    selectedButton.current?.focus();
  }, [selected]);

  const firstWeekday = new Date(`${days[0].date}T12:00:00`).getDay();

  function handleKey(event: KeyboardEvent<HTMLButtonElement>) {
    const offset = arrowOffsets[event.key];
    if (!offset) return;
    event.preventDefault();
    focusAfterMove.current = true;
    onMove(offset);
  }

  return (
    <div className="month-calendar" role="group" aria-label={label}>
      {weekdays.map((day) => <span className="month-weekday" key={day}>{day}</span>)}
      {Array.from({ length: firstWeekday }, (_, index) => (
        <span key={index} aria-hidden="true" />
      ))}
      {days.map(({ date, items }, index) => {
        const active = date === selected;
        const label = dateFormat.format(new Date(`${date}T12:00:00`));
        const itemLabel = items.length === 1 ? "item" : "items";
        return (
          <button
            className="month-day"
            key={date}
            type="button"
            ref={active ? selectedButton : undefined}
            tabIndex={active ? 0 : -1}
            aria-pressed={active}
            aria-current={date === today ? "date" : undefined}
            aria-label={`${label}, ${items.length} ${itemLabel}`}
            onClick={() => onSelect(date)}
            onKeyDown={handleKey}
          >
            <span className="month-day-top" aria-hidden="true">
              <span>{index + 1}</span>
              {items.length > 0 && <span className="month-day-count">{items.length}</span>}
            </span>
            {items.length > 0 && (
              <span className="month-day-title" aria-hidden="true">{items[0].title}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
