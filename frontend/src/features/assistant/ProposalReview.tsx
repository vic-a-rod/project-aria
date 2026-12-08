import type { AssistantProposal } from "./types";

const dateLabel = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeZone: "UTC" });

function formatDate(value: unknown): string {
  if (typeof value !== "string") return "";
  const day = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(day.getTime()) ? value : dateLabel.format(day);
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "Not set";
  if (typeof value === "object") return JSON.stringify(value, null, 2);
  return String(value);
}

function eventDateRange(start: unknown, end: unknown): string {
  const firstDay = formatDate(start);
  if (typeof end !== "string") return firstDay;
  const lastDay = new Date(`${end}T00:00:00Z`);
  if (Number.isNaN(lastDay.getTime())) return firstDay;
  // The saved end date is exclusive. Show the last day the event actually covers.
  lastDay.setUTCDate(lastDay.getUTCDate() - 1);
  const lastLabel = dateLabel.format(lastDay);
  return firstDay === lastLabel ? firstDay : `${firstDay} – ${lastLabel}`;
}

function formatTime(value: unknown, timeZone: unknown): string {
  if (typeof value !== "string") return "";
  try {
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: typeof timeZone === "string" ? timeZone : "UTC",
    }).format(new Date(value));
  } catch (error) {
    if (error instanceof RangeError) return value;
    throw error;
  }
}

type ReviewField = [label: string, value: unknown];

function reviewFields(change: AssistantProposal["changes"][number]): ReviewField[] | null {
  if (change.before != null || !change.after || typeof change.after !== "object") return null;
  const record = change.after as Record<string, unknown>;
  if (change.field === "task") {
    return [
      ["Title", record.title],
      ["Due", formatDate(record.due_date) || "No deadline"],
      ["Estimated time", typeof record.estimated_minutes === "number"
        ? `${record.estimated_minutes} min` : ""],
      ["Category", record.category],
      ["Importance", typeof record.importance === "number" ? `${record.importance} of 5` : ""],
      ["Starts", formatDate(record.start_date)],
      ["Project", record.project],
      ["Tags", Array.isArray(record.tags) ? record.tags.join(", ") : ""],
      ["Schedule", typeof record.is_fixed === "boolean" ? (record.is_fixed ? "Fixed" : "Flexible") : ""],
      ["Repeats", record.recurrence],
      ["Description", record.description],
      ["Notes", record.notes],
    ];
  }
  if (change.field === "event") {
    const timing: ReviewField[] = record.all_day
      ? [["When", `${eventDateRange(record.start_date, record.end_date)} · All day`]]
      : [
          ["Starts", formatTime(record.start_at, record.time_zone)],
          ["Ends", formatTime(record.end_at, record.time_zone)],
          ["Time zone", record.time_zone],
        ];
    return [
      ["Title", record.title],
      ...timing,
      ["Type", typeof record.kind === "string"
        ? record.kind.charAt(0).toUpperCase() + record.kind.slice(1) : ""],
      ["Availability", typeof record.blocks_time === "boolean"
        ? (record.blocks_time ? "Busy · blocks time" : "Free · leaves time open") : ""],
      ["Location", record.location],
      ["Calendar", record.calendar_name],
      ["Schedule", typeof record.is_fixed === "boolean" ? (record.is_fixed ? "Fixed" : "Flexible") : ""],
      ["Repeats", record.recurrence_rule],
      ["Description", record.description],
    ];
  }
  return null;
}

export function ProposalReview({ proposal }: { proposal: AssistantProposal }) {
  return (
    <div className="assistant-proposal">
      <strong>Proposed change</strong>
      <p>{proposal.summary}</p>
      {proposal.changes.map((change) => {
        const fields = reviewFields(change);
        if (fields) {
          return (
            <dl className="assistant-proposal-fields" key={change.field}>
              {fields.filter(([, value]) => value != null && value !== "").map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{formatValue(value)}</dd>
                </div>
              ))}
            </dl>
          );
        }
        return (
          <div className="assistant-proposal-change" key={change.field}>
            <strong>{change.field.replaceAll("_", " ")}</strong>
            <dl>
              <dt>Before</dt>
              <dd>{formatValue(change.before)}</dd>
              <dt>After</dt>
              <dd>{formatValue(change.after)}</dd>
            </dl>
          </div>
        );
      })}
    </div>
  );
}
