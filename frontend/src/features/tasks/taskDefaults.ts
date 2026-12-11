import type { NewTask } from "./types";

export const taskCategories = [
  "Personal",
  "Education",
  "Career",
  "Software projects",
  "Appointments",
] as const;

export const taskImportanceLevels = [
  { value: 1, label: "Optional" },
  { value: 2, label: "Suggested" },
  { value: 3, label: "Needed" },
  { value: 4, label: "Required" },
  { value: 5, label: "Highest" },
] as const;

export function createEmptyTask(): NewTask {
  return {
    title: "",
    category: "Personal",
    due_date: null,
    estimated_minutes: 30,
    importance: 3,
  };
}

