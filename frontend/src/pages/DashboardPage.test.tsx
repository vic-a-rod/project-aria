import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { eventApi } from "../features/events/api";
import type { CalendarEvent } from "../features/events/types";
import { profileApi } from "../features/profiles/api";
import { taskApi } from "../features/tasks/api";
import type { Task } from "../features/tasks/types";
import { ASSISTANT_DATA_CHANGED_EVENT } from "../lib/api";
import { DashboardPage } from "./DashboardPage";

vi.mock("../features/tasks/api", () => ({
  taskApi: {
    list: vi.fn(),
    create: vi.fn(),
    setCompleted: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
}));

vi.mock("../features/events/api", () => ({
  eventApi: {
    list: vi.fn(),
    create: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
  },
}));

vi.mock("../features/profiles/api", () => ({
  profileApi: {
    list: vi.fn(),
    create: vi.fn(),
  },
}));

const fictionalTask: Task = {
  id: 41,
  title: "Review fictional course syllabus",
  description: "",
  category: "Education",
  project: null,
  tags: ["fictional"],
  start_date: null,
  due_date: "2030-01-15",
  estimated_minutes: 25,
  importance: 3,
  is_completed: false,
  completed_at: null,
  is_fixed: false,
  recurrence: null,
  recurrence_time_zone: null,
  notes: "",
  created_at: "2029-12-01T12:00:00Z",
  updated_at: "2029-12-01T12:00:00Z",
  priority: {
    score: 35,
    reasons: [
      "Importance: Needed (×1.6).",
      "Deadline: Due in 42 days (×1.2).",
      "Estimated time: 25 min to schedule across 43 days, including today (×1.01).",
    ],
  },
};

const fictionalEvent: CalendarEvent = {
  id: 1,
  title: "Fictional planning session",
  description: "",
  kind: "event",
  all_day: false,
  start_at: "2040-03-09T19:00:00+02:00",
  end_at: "2040-03-09T20:00:00+02:00",
  start_date: null,
  end_date: null,
  time_zone: "Europe/Athens",
  is_fixed: true,
  blocks_time: true,
  recurrence_rule: null,
  recurrence_time_zone: null,
  location: "",
  calendar_name: "Aria",
  source_type: "local",
  source_reference: null,
  created_at: "2040-03-08T12:00:00Z",
  updated_at: "2040-03-08T12:00:00Z",
};

function taskPanelQueries() {
  return within(screen.getByRole("region", { name: "Your responsibilities" }));
}

const mockedTaskApi = vi.mocked(taskApi);
const mockedEventApi = vi.mocked(eventApi);
const mockedProfileApi = vi.mocked(profileApi);

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

describe("DashboardPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockedEventApi.list.mockResolvedValue([]);
    mockedProfileApi.list.mockResolvedValue([
      {
        id: "local-default",
        display_name: "Local User",
        created_at: "2026-11-18T19:00:00Z",
        updated_at: "2026-11-18T19:00:00Z",
      },
    ]);
  });

  it("shows loading and then an empty local workspace", async () => {
    const request = deferred<Task[]>();
    mockedTaskApi.list.mockReturnValue(request.promise);

    render(<DashboardPage />);

    expect(screen.getByText("Loading your local tasks…")).toBeInTheDocument();
    request.resolve([]);

    expect(await screen.findByText("Your local workspace is ready.")).toBeInTheDocument();
    expect(screen.getByText(/empty schedule is valid/i)).toBeInTheDocument();
    const nextUp = within(screen.getByRole("region", { name: "Next up" }));
    expect(nextUp.getByText("No open tasks.")).toBeInTheDocument();
    expect(await nextUp.findByText("No upcoming events.")).toBeInTheDocument();
    expect(screen.getByText(/no account, cloud sync, or AI service is required/i)).toBeInTheDocument();
  });

  it("shows the first open task and upcoming event above the full ordered lists", async () => {
    vi.spyOn(Date, "now").mockReturnValue(Date.parse("2040-03-09T15:00:00Z"));
    const earliestDue = { ...fictionalTask, title: "First fictional task" };
    const laterDue = {
      ...fictionalTask, id: 42, title: "Later fictional task", due_date: "2030-01-20",
    };
    const noDueDate = { ...fictionalTask, id: 43, title: "Undated fictional task", due_date: null };
    const lowerPriority = {
      ...fictionalTask,
      id: 44,
      title: "Lower priority fictional task",
      due_date: "2030-01-10",
      priority: { ...fictionalTask.priority, score: 25 },
    };
    const completed = {
      ...fictionalTask,
      id: 45,
      title: "Completed fictional task",
      is_completed: true,
      priority: { ...fictionalTask.priority, score: 90 },
    };
    const pastEvent = {
      ...fictionalEvent,
      id: 2,
      title: "Past fictional meeting",
      start_at: "2040-03-09T12:00:00Z",
      end_at: "2040-03-09T13:00:00Z",
      time_zone: "UTC",
    };
    const laterEvent = {
      ...fictionalEvent,
      id: 3,
      title: "Later fictional meeting",
      start_at: "2040-03-09T18:00:00Z",
      end_at: "2040-03-09T19:00:00Z",
      time_zone: "UTC",
    };
    mockedTaskApi.list.mockResolvedValue([completed, noDueDate, laterDue, lowerPriority, earliestDue]);
    mockedEventApi.list.mockResolvedValue([laterEvent, fictionalEvent, pastEvent]);

    render(<DashboardPage />);

    const nextUp = screen.getByRole("region", { name: "Next up" });
    const taskPanel = screen.getByRole("region", { name: "Your responsibilities" });
    const eventPanel = screen.getByRole("region", { name: "Calendar events" });
    expect(nextUp.compareDocumentPosition(taskPanel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(nextUp.compareDocumentPosition(eventPanel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(await within(nextUp).findByText(earliestDue.title)).toBeInTheDocument();
    expect(await within(nextUp).findByText(fictionalEvent.title)).toBeInTheDocument();
    expect(within(nextUp).getByText(/Priority 35/)).toHaveTextContent("Due 2030-01-15");
    expect(within(nextUp).queryByText(pastEvent.title)).not.toBeInTheDocument();
    expect(within(taskPanel).getAllByRole("listitem").map((row) => row.querySelector("strong")?.textContent))
      .toEqual([earliestDue, laterDue, noDueDate, lowerPriority, completed].map((task) => task.title));
    expect(within(eventPanel).getAllByRole("listitem").map((row) => row.querySelector("strong")?.textContent))
      .toEqual([pastEvent, fictionalEvent, laterEvent].map((event) => event.title));
  });

  it("includes an all-day event starting today and skips one that already ended", async () => {
    vi.spyOn(Date, "now").mockReturnValue(new Date(2040, 2, 9, 12).getTime());
    const todayEvent = {
      ...fictionalEvent,
      title: "Fictional all-day workshop",
      all_day: true,
      start_at: null,
      end_at: null,
      start_date: "2040-03-09",
      end_date: "2040-03-10",
    };
    const yesterdayEvent = {
      ...todayEvent,
      id: 2,
      title: "Yesterday’s fictional workshop",
      start_date: "2040-03-08",
      end_date: "2040-03-09",
    };
    mockedTaskApi.list.mockResolvedValue([]);
    mockedEventApi.list.mockResolvedValue([yesterdayEvent, todayEvent]);

    render(<DashboardPage />);

    const nextUp = within(screen.getByRole("region", { name: "Next up" }));
    expect(await nextUp.findByText(todayEvent.title)).toBeInTheDocument();
    expect(nextUp.getByText("2040-03-09 · all day")).toBeInTheDocument();
    expect(nextUp.queryByText(yesterdayEvent.title)).not.toBeInTheDocument();
  });

  it("reloads tasks after an assistant task mutation succeeds", async () => {
    mockedTaskApi.list
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce([fictionalTask]);

    render(<DashboardPage />);
    await screen.findByText("Your local workspace is ready.");

    window.dispatchEvent(
      new CustomEvent(ASSISTANT_DATA_CHANGED_EVENT, { detail: "tasks.create" }),
    );

    expect(await taskPanelQueries().findByText(fictionalTask.title)).toBeInTheDocument();
    expect(mockedTaskApi.list).toHaveBeenCalledTimes(2);
  });

  it("shows an API failure and retries the local load", async () => {
    const user = userEvent.setup();
    mockedTaskApi.list
      .mockRejectedValueOnce(new Error("Aria API returned 503"))
      .mockResolvedValueOnce([]);

    render(<DashboardPage />);

    const responsibilities = screen
      .getByText("Your responsibilities")
      .closest<HTMLElement>(".task-panel");
    expect(responsibilities).not.toBeNull();
    const alert = await within(responsibilities!).findByRole("alert");
    expect(alert).toHaveTextContent("The local API is unavailable");

    await user.click(within(alert).getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(mockedTaskApi.list).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Your local workspace is ready.")).toBeInTheDocument();
    expect(within(responsibilities!).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("creates a fictional task through the quick-capture form", async () => {
    const user = userEvent.setup();
    mockedTaskApi.list.mockResolvedValue([]);
    mockedTaskApi.create.mockResolvedValue(fictionalTask);

    render(<DashboardPage />);
    await screen.findByText("Your local workspace is ready.");

    const titleInput = screen.getByLabelText("What needs doing?");
    const form = titleInput.closest("form");
    expect(form).not.toBeNull();
    const quickCapture = within(form!);

    await user.type(titleInput, `  ${fictionalTask.title}  `);
    await user.selectOptions(quickCapture.getByLabelText("Category"), fictionalTask.category);
    const importance = quickCapture.getByRole("combobox", { name: "Importance" });
    expect(within(importance).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Optional", "Suggested", "Needed", "Required", "Highest",
    ]);
    expect(importance).toHaveDisplayValue("Needed");
    await user.selectOptions(importance, "Required");
    await user.clear(quickCapture.getByLabelText("Estimated time (minutes)"));
    await user.type(
      quickCapture.getByLabelText("Estimated time (minutes)"),
      String(fictionalTask.estimated_minutes),
    );
    await user.click(quickCapture.getByRole("button", { name: "Add to Aria" }));

    await waitFor(() =>
      expect(mockedTaskApi.create).toHaveBeenCalledWith(
        expect.objectContaining({
          title: fictionalTask.title,
          category: fictionalTask.category,
          estimated_minutes: fictionalTask.estimated_minutes,
          importance: 4,
        }),
      ),
    );
    expect(await taskPanelQueries().findByText(fictionalTask.title)).toBeInTheDocument();
    expect(screen.getByLabelText(`Priority score ${fictionalTask.priority.score}`)).toBeInTheDocument();
    expect(screen.getByLabelText("What needs doing?")).toHaveValue("");
  });

  it("completes and reopens a task while preserving its presentation", async () => {
    const user = userEvent.setup();
    const completedTask: Task = {
      ...fictionalTask,
      is_completed: true,
      priority: { score: 0, reasons: ["Task is complete."] },
    };
    mockedTaskApi.list.mockResolvedValue([fictionalTask]);
    mockedTaskApi.setCompleted
      .mockResolvedValueOnce(completedTask)
      .mockResolvedValueOnce(fictionalTask);

    render(<DashboardPage />);

    const taskTitle = await taskPanelQueries().findByText(fictionalTask.title);
    const taskRow = taskTitle.closest("li");
    expect(taskRow).not.toBeNull();
    expect(taskRow).toHaveTextContent(`${fictionalTask.category} · 25 min`);
    const explanation = within(taskRow!).getByText("Why this priority?");
    await user.click(explanation);
    expect(Array.from(explanation.parentElement!.querySelectorAll("p"), (row) => row.textContent))
      .toEqual([
        "These three factors multiply together to set the priority score.",
        ...fictionalTask.priority.reasons,
      ]);

    await user.click(screen.getByRole("button", { name: `Complete ${fictionalTask.title}` }));

    await waitFor(() =>
      expect(mockedTaskApi.setCompleted).toHaveBeenLastCalledWith(fictionalTask.id, true),
    );
    const reopen = await screen.findByRole("button", { name: `Reopen ${fictionalTask.title}` });
    expect(reopen).toHaveAttribute("aria-pressed", "true");

    await user.click(reopen);

    await waitFor(() =>
      expect(mockedTaskApi.setCompleted).toHaveBeenLastCalledWith(fictionalTask.id, false),
    );
    expect(
      await screen.findByRole("button", { name: `Complete ${fictionalTask.title}` }),
    ).toHaveAttribute("aria-pressed", "false");
  });

  it("edits every currently exposed task field and updates dashboard state", async () => {
    const user = userEvent.setup();
    const detailedTask: Task = {
      ...fictionalTask,
      description: "A fictional planning exercise.",
      project: "Project Aurora",
      start_date: "2030-01-10",
      recurrence: "FREQ=WEEKLY",
      recurrence_time_zone: "UTC",
      notes: "Use only invented course details.",
    };
    const updatedTask: Task = {
      ...detailedTask,
      title: "Draft fictional study outline",
      description: "Updated fictional planning exercise.",
      category: "Software projects",
      project: "Project Aria",
      tags: ["fictional", "planning"],
      start_date: "2030-01-11",
      due_date: "2030-01-20",
      estimated_minutes: 60,
      importance: 5,
      is_completed: true,
      is_fixed: true,
      recurrence: "FREQ=WEEKLY;BYDAY=MO",
      recurrence_time_zone: "America/Phoenix",
      notes: "Still contains no real user data.",
      priority: { score: 0, reasons: ["Task is complete."] },
    };
    mockedTaskApi.list.mockResolvedValue([detailedTask]);
    mockedTaskApi.update.mockResolvedValue(updatedTask);

    render(<DashboardPage />);
    await taskPanelQueries().findByText(detailedTask.title);

    await user.click(
      screen.getByRole("button", { name: `Edit ${detailedTask.title}` }),
    );

    const dialog = screen.getByRole("dialog", { name: "Edit task" });
    const editor = within(dialog);
    expect(editor.getByLabelText("Title")).toHaveFocus();
    expect(editor.getByLabelText("Description")).toHaveValue(detailedTask.description);
    expect(editor.getByLabelText("Project")).toHaveValue(detailedTask.project);
    expect(editor.getByLabelText("Start date")).toHaveValue(detailedTask.start_date);
    expect(editor.getByLabelText("Finish by")).toHaveValue(detailedTask.due_date);
    expect(editor.getByLabelText("Importance")).toHaveDisplayValue("Needed");
    expect(editor.getByLabelText("Recurrence rule")).toHaveValue(detailedTask.recurrence);
    expect(editor.getByLabelText("Recurrence time zone")).toHaveValue(
      detailedTask.recurrence_time_zone,
    );
    expect(editor.getByLabelText("Notes")).toHaveValue(detailedTask.notes);

    await user.clear(editor.getByLabelText("Title"));
    await user.type(editor.getByLabelText("Title"), updatedTask.title);
    await user.clear(editor.getByLabelText("Description"));
    await user.type(editor.getByLabelText("Description"), updatedTask.description);
    await user.clear(editor.getByLabelText("Category"));
    await user.type(editor.getByLabelText("Category"), updatedTask.category);
    await user.clear(editor.getByLabelText("Project"));
    await user.type(editor.getByLabelText("Project"), updatedTask.project!);
    await user.clear(editor.getByLabelText("Tags (comma separated)"));
    await user.type(editor.getByLabelText("Tags (comma separated)"), "fictional, planning");
    await user.clear(editor.getByLabelText("Start date"));
    await user.type(editor.getByLabelText("Start date"), updatedTask.start_date!);
    await user.clear(editor.getByLabelText("Finish by"));
    await user.type(editor.getByLabelText("Finish by"), updatedTask.due_date!);
    await user.clear(editor.getByLabelText("Estimated time (minutes)"));
    await user.type(editor.getByLabelText("Estimated time (minutes)"), "60");
    await user.selectOptions(editor.getByLabelText("Importance"), "Highest");
    await user.clear(editor.getByLabelText("Recurrence rule"));
    await user.type(editor.getByLabelText("Recurrence rule"), updatedTask.recurrence!);
    await user.clear(editor.getByLabelText("Recurrence time zone"));
    await user.type(
      editor.getByLabelText("Recurrence time zone"),
      updatedTask.recurrence_time_zone!,
    );
    await user.clear(editor.getByLabelText("Notes"));
    await user.type(editor.getByLabelText("Notes"), updatedTask.notes);
    await user.click(editor.getByLabelText("Fixed commitment"));
    await user.click(editor.getByLabelText("Completed"));
    await user.click(editor.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(mockedTaskApi.update).toHaveBeenCalledWith(
        detailedTask.id,
        expect.objectContaining({
          title: updatedTask.title,
          description: updatedTask.description,
          category: updatedTask.category,
          project: updatedTask.project,
          tags: updatedTask.tags,
          start_date: updatedTask.start_date,
          due_date: updatedTask.due_date,
          estimated_minutes: updatedTask.estimated_minutes,
          importance: updatedTask.importance,
          is_completed: updatedTask.is_completed,
          is_fixed: updatedTask.is_fixed,
          recurrence: updatedTask.recurrence,
          recurrence_time_zone: updatedTask.recurrence_time_zone,
          notes: updatedTask.notes,
        }),
      ),
    );
    expect(screen.queryByRole("dialog", { name: "Edit task" })).not.toBeInTheDocument();
    expect(await taskPanelQueries().findByText(updatedTask.title)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Task changes saved locally");
    expect(within(screen.getByLabelText("Task overview")).getByText("open tasks").closest("article"))
      .toHaveTextContent("0open tasks");
  }, 15_000);

  it("cancels editing with Escape and restores focus without saving", async () => {
    const user = userEvent.setup();
    mockedTaskApi.list.mockResolvedValue([fictionalTask]);

    render(<DashboardPage />);
    await taskPanelQueries().findByText(fictionalTask.title);
    const editButton = screen.getByRole("button", { name: `Edit ${fictionalTask.title}` });

    await user.click(editButton);
    const title = within(screen.getByRole("dialog")).getByLabelText("Title");
    await user.clear(title);
    await user.type(title, "Unsaved fictional title");
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(mockedTaskApi.update).not.toHaveBeenCalled();
    expect(taskPanelQueries().getByText(fictionalTask.title)).toBeInTheDocument();
    await waitFor(() => expect(editButton).toHaveFocus());
  });

  it("requires deletion confirmation, supports cancel, and deletes after confirmation", async () => {
    const user = userEvent.setup();
    mockedTaskApi.list.mockResolvedValue([fictionalTask]);
    mockedTaskApi.remove.mockResolvedValue(undefined);

    render(<DashboardPage />);
    await taskPanelQueries().findByText(fictionalTask.title);
    const deleteButton = screen.getByRole("button", {
      name: `Delete ${fictionalTask.title}`,
    });

    await user.click(deleteButton);
    const firstConfirmation = screen.getByRole("alertdialog");
    expect(within(firstConfirmation).getByRole("button", { name: "Keep task" })).toHaveFocus();
    await user.click(within(firstConfirmation).getByRole("button", { name: "Keep task" }));

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(mockedTaskApi.remove).not.toHaveBeenCalled();
    expect(taskPanelQueries().getByText(fictionalTask.title)).toBeInTheDocument();
    await waitFor(() => expect(deleteButton).toHaveFocus());

    await user.click(deleteButton);
    await user.click(
      within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete task" }),
    );

    await waitFor(() => expect(mockedTaskApi.remove).toHaveBeenCalledWith(fictionalTask.id));
    expect(taskPanelQueries().queryByText(fictionalTask.title)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Task deleted");
    expect(screen.getByText("Your responsibilities")).toHaveFocus();
  });

  it("keeps dialogs open and reports edit and delete API failures", async () => {
    const user = userEvent.setup();
    mockedTaskApi.list.mockResolvedValue([fictionalTask]);
    mockedTaskApi.update.mockRejectedValue(new Error("Aria API returned 500"));
    mockedTaskApi.remove.mockRejectedValue(new Error("Aria API returned 503"));

    render(<DashboardPage />);
    await taskPanelQueries().findByText(fictionalTask.title);

    await user.click(screen.getByRole("button", { name: `Edit ${fictionalTask.title}` }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save changes" }));

    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent(
      "could not save those changes",
    );
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));

    await user.click(screen.getByRole("button", { name: `Delete ${fictionalTask.title}` }));
    const confirmation = screen.getByRole("alertdialog");
    await user.click(within(confirmation).getByRole("button", { name: "Delete task" }));

    expect(await within(confirmation).findByRole("alert")).toHaveTextContent(
      "could not delete that task",
    );
    expect(taskPanelQueries().getByText(fictionalTask.title)).toBeInTheDocument();
  });

  it("searches task metadata and combines category and completion filters", async () => {
    const user = userEvent.setup();
    const completedCareerTask: Task = {
      ...fictionalTask,
      id: 42,
      title: "Archive fictional application notes",
      description: "Close the invented internship exercise.",
      category: "Career",
      project: "Project Comet",
      tags: ["portfolio", "fictional"],
      is_completed: true,
      completed_at: "2030-01-02T12:00:00Z",
      priority: { score: 0, reasons: ["Task is complete."] },
    };
    const openCareerTask: Task = {
      ...fictionalTask,
      id: 43,
      title: "Draft fictional portfolio summary",
      category: "Career",
      project: "Project Comet",
      tags: ["portfolio"],
    };
    mockedTaskApi.list.mockResolvedValue([
      fictionalTask,
      completedCareerTask,
      openCareerTask,
    ]);

    render(<DashboardPage />);
    await taskPanelQueries().findByText(fictionalTask.title);
    const taskPanel = screen.getByText("Your responsibilities").closest<HTMLElement>(".task-panel");
    expect(taskPanel).not.toBeNull();
    const taskControls = within(taskPanel!);

    expect(screen.getByText("Showing 3 of 3 tasks")).toBeInTheDocument();
    await user.type(taskControls.getByLabelText("Search tasks"), "project comet");

    expect(taskPanelQueries().queryByText(fictionalTask.title)).not.toBeInTheDocument();
    expect(taskPanelQueries().getByText(completedCareerTask.title)).toBeInTheDocument();
    expect(taskPanelQueries().getByText(openCareerTask.title)).toBeInTheDocument();
    expect(screen.getByText("Showing 2 of 3 tasks")).toBeInTheDocument();

    await user.selectOptions(taskControls.getByLabelText("Status"), "completed");
    expect(taskPanelQueries().getByText(completedCareerTask.title)).toBeInTheDocument();
    expect(taskPanelQueries().queryByText(openCareerTask.title)).not.toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 3 tasks")).toBeInTheDocument();

    await user.selectOptions(taskControls.getByLabelText("Category"), "Education");
    expect(screen.getByText("No tasks match these filters.")).toBeInTheDocument();
    expect(screen.getByText("Try a different search, category, or status.")).toBeInTheDocument();
  });
});

