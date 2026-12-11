import { taskImportanceLevels } from "../tasks/taskDefaults";
import type { AssistantProposal } from "./types";

type PreviewField = readonly [label: string, value: string | undefined];

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function text(value: unknown): string | undefined {
  return typeof value === "string" ? value.trim() || undefined : undefined;
}

function dateParts(value: unknown) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text(value) ?? "");
  return match ? { day: `${match[2]}/${match[3]}`, year: match[1] } : undefined;
}

function dateRange(start: string, end?: string): string {
  return end && start !== end ? `${start} – ${end}` : start;
}

function timedDate(value: unknown, timeZone: string) {
  const timestamp = Date.parse(text(value) ?? "");
  if (!Number.isFinite(timestamp)) return undefined;

  function format(zone: string) {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "numeric", minute: "2-digit", timeZoneName: "short",
    }).formatToParts(timestamp);
    const part = (name: Intl.DateTimeFormatPartTypes) =>
      parts.find(({ type }) => type === name)?.value ?? "";
    const day = `${part("month")}/${part("day")}`;
    const time = `${part("hour")}:${part("minute")} ${part("dayPeriod")}`;
    return { display: `${day} · ${time} ${part("timeZoneName")}`, year: part("year") };
  }

  try {
    return format(timeZone);
  } catch {
    return format("UTC");
  }
}

function eventFields(value: unknown): PreviewField[] {
  const event = record(value);
  if (!event) return [];
  const timing: PreviewField[] = [];
  if (event.all_day === true) {
    const start = dateParts(event.start_date);
    const endExclusive = Date.parse(text(event.end_date) ?? "");
    const lastDay = Number.isFinite(endExclusive)
      ? dateParts(new Date(endExclusive - 86_400_000).toISOString().slice(0, 10))
      : undefined;
    timing.push(
      ["Date", start && dateRange(start.day, lastDay?.day)],
      ["Year", start && dateRange(start.year, lastDay?.year)],
      ["Time", "All day"],
    );
  } else {
    const zone = text(event.time_zone) ?? "UTC";
    const start = timedDate(event.start_at, zone);
    const end = timedDate(event.end_at, zone);
    timing.push(
      ["Starts", start?.display],
      ["Ends", end?.display],
      ["Year", start && dateRange(start.year, end?.year)],
    );
  }
  const kind = text(event.kind);
  return [
    ["Title", text(event.title)],
    ...timing,
    ["Type", kind && kind[0].toUpperCase() + kind.slice(1)],
    ["Location", text(event.location)],
    ["Availability", typeof event.blocks_time === "boolean"
      ? (event.blocks_time ? "Blocks availability" : "Does not block availability")
      : undefined],
  ];
}

function taskFields(value: unknown): PreviewField[] {
  const task = record(value);
  if (!task) return [];
  const due = dateParts(task.due_date);
  return [
    ["Title", text(task.title)],
    ["Category", text(task.category)],
    ["Finish by", due ? `${due.day} (${due.year})` : "No deadline"],
    ["Estimated time", typeof task.estimated_minutes === "number"
      ? `${task.estimated_minutes} min` : undefined],
    ["Importance", taskImportanceLevels.find(({ value }) => value === task.importance)?.label],
  ];
}

function PreviewFields({ fields }: { fields: PreviewField[] }) {
  return (
    <dl className="assistant-preview-fields">
      {fields.map(([label, value]) => value && (
        <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
      ))}
    </dl>
  );
}

export function AssistantEventDetails({ event }: { event: unknown }) {
  const fields = eventFields(event);
  return fields.some(([, value]) => value) ? <PreviewFields fields={fields} /> : null;
}

export function AssistantTaskDetails({ task }: { task: unknown }) {
  const fields = taskFields(task);
  return fields.length > 0 ? <PreviewFields fields={fields} /> : null;
}

export function AssistantProposalPreview({ proposal }: { proposal: AssistantProposal }) {
  let fields: PreviewField[] = [];
  if (proposal.action === "events.create") {
    fields = eventFields(proposal.changes.find(({ field }) => field === "event")?.after);
  } else if (proposal.action === "tasks.create") {
    fields = taskFields(proposal.changes.find(({ field }) => field === "task")?.after);
  } else if (proposal.action === "tasks.complete") {
    const status = proposal.changes.find(({ field }) => field === "is_completed");
    if (status?.after === true) fields = [["Status", "Completed"]];
  }
  return (
    <div className="assistant-proposal">
      <strong>Proposed change</strong>
      {fields.some(([, value]) => value)
        ? <PreviewFields fields={fields} />
        : <p>{proposal.summary}</p>}
    </div>
  );
}
