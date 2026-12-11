import { useEffect, useState } from "react";
import { eventStartTime, formatEventStart } from "../features/events/eventTiming";
import type { CalendarEvent } from "../features/events/types";
import type { Task } from "../features/tasks/types";

interface NextUpProps {
  task: Task | undefined;
  tasksLoading: boolean;
  taskError: string;
  eventState: { events: CalendarEvent[]; loading: boolean; error: string };
}

export function NextUp({ task, tasksLoading, taskError, eventState }: NextUpProps) {
  const [now, setNow] = useState(Date.now);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const today = new Date(now).setHours(0, 0, 0, 0);
  const event = eventState.events.find((candidate) => {
    const startsAt = eventStartTime(candidate);
    return Number.isFinite(startsAt) && startsAt >= (candidate.all_day ? today : now);
  });

  return (
    <section className="next-up" aria-labelledby="next-up-title">
      <h2 id="next-up-title">Next up</h2>
      <div className="next-up-items" aria-live="polite">
        <div className="next-up-item">
          <h3>Top open task</h3>
          {tasksLoading ? (
            <p>Loading tasks…</p>
          ) : task ? (
            <>
              <p><strong>{task.title}</strong></p>
              <p className="next-up-detail">
                Priority {task.priority.score}
                {task.due_date && <> · Due <time dateTime={task.due_date}>{task.due_date}</time></>}
              </p>
            </>
          ) : (
            <p>{taskError ? "Tasks unavailable." : "No open tasks."}</p>
          )}
        </div>
        <div className="next-up-item">
          <h3>Next event</h3>
          {eventState.loading ? (
            <p>Loading events…</p>
          ) : event ? (
            <>
              <p><strong>{event.title}</strong></p>
              <p className="next-up-detail">
                <time dateTime={(event.all_day ? event.start_date : event.start_at) ?? undefined}>
                  {formatEventStart(event)}
                </time>
              </p>
            </>
          ) : (
            <p>{eventState.error ? "Events unavailable." : "No upcoming events."}</p>
          )}
        </div>
      </div>
    </section>
  );
}
