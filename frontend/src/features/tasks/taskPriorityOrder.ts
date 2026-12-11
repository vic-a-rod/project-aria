import type { Task } from "./types";

export function compareTaskPriority(left: Task, right: Task): number {
  return (
    Number(left.is_completed) - Number(right.is_completed) ||
    right.priority.score - left.priority.score ||
    Number(left.due_date === null) - Number(right.due_date === null) ||
    (left.due_date ?? "").localeCompare(right.due_date ?? "") ||
    left.id - right.id
  );
}
