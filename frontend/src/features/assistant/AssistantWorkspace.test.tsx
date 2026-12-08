import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { assistantApi } from "./api";
import { AssistantWorkspace } from "./AssistantWorkspace";
import type { AssistantResult } from "./types";
import { ASSISTANT_DATA_CHANGED_EVENT } from "../../lib/api";

vi.mock("./api", () => ({
  assistantApi: {
    send: vi.fn(),
    confirm: vi.fn(),
  },
}));

const preview: AssistantResult = {
  command_name: "tasks.create",
  correlation_id: "11111111-1111-4111-8111-111111111111",
  status: "requires_confirmation",
  data: {},
  warnings: [],
  evidence: [
    {
      source_type: "user_input",
      reference_id: "request:fictional",
      summary: "The typed request asked to create a fictional task.",
      observed_at: "2026-11-24T09:00:00Z",
    },
  ],
  reasoning: [
    {
      code: "explicit_task_creation_request",
      summary: "The explicit request maps to a task creation preview.",
      details: {},
    },
  ],
  proposals: [
    {
      proposal_id: "22222222-2222-4222-8222-222222222222",
      action: "tasks.create",
      summary: "Create a fictional demo task.",
      changes: [
        {
          field: "task",
          before: null,
          after: {
            title: "Review fictional brief",
            due_date: "2026-12-08",
            estimated_minutes: 30,
            category: "Personal",
            recurrence_time_zone: null,
          },
        },
      ],
    },
  ],
  clarification: null,
  confirmation: {
    confirmation_id: "33333333-3333-4333-8333-333333333333",
    proposal_id: "22222222-2222-4222-8222-222222222222",
    token: "fictional-confirmation-token",
    expires_at: "2026-11-24T09:10:00Z",
    reason: "Creating the task changes saved local data.",
  },
  display_summary: "Ready to create the fictional task.",
  speakable_text: "Ready to create the task.",
};

const completed: AssistantResult = {
  ...preview,
  status: "succeeded",
  data: { task: { id: 7, title: "Review fictional brief" } },
  proposals: [],
  confirmation: null,
  display_summary: "Created “Review fictional brief” in your local task list.",
  speakable_text: "Created Review fictional brief.",
};

const mockedApi = vi.mocked(assistantApi);

describe("AssistantWorkspace", () => {
  beforeEach(() => vi.clearAllMocks());

  it("shows a mutation preview and executes only after confirmation", async () => {
    const user = userEvent.setup();
    const onDataChanged = vi.fn();
    window.addEventListener(ASSISTANT_DATA_CHANGED_EVENT, onDataChanged);
    mockedApi.send.mockResolvedValue(preview);
    mockedApi.confirm.mockResolvedValue(completed);

    render(<AssistantWorkspace />);
    await user.type(screen.getByLabelText("Ask Aria"), "add task: Review fictional brief");
    await user.click(screen.getByRole("button", { name: "Send request" }));

    expect(mockedApi.send).toHaveBeenCalledWith("add task: Review fictional brief");
    const proposal = await screen.findByText("Proposed change");
    const result = proposal.closest<HTMLElement>(".assistant-result");
    expect(result).not.toBeNull();
    expect(within(result!).getByText("Review fictional brief")).toBeInTheDocument();
    expect(within(result!).getByText("Dec 8, 2026")).toBeInTheDocument();
    expect(within(result!).getByText("30 min")).toBeInTheDocument();
    expect(within(result!).queryByText(/recurrence_time_zone/)).not.toBeInTheDocument();
    expect(within(result!).queryByText("Before")).not.toBeInTheDocument();
    expect(within(result!).getByText(/changes saved local data/i)).toBeInTheDocument();
    expect(onDataChanged).not.toHaveBeenCalled();

    await user.click(within(result!).getByRole("button", { name: "Confirm and save" }));

    await waitFor(() => expect(mockedApi.confirm).toHaveBeenCalledWith(preview.confirmation));
    expect(await screen.findByText(/Created “Review fictional brief”/)).toBeInTheDocument();
    expect(onDataChanged).toHaveBeenCalledOnce();
    expect((onDataChanged.mock.calls[0][0] as CustomEvent<string>).detail).toBe(
      "tasks.create",
    );
    window.removeEventListener(ASSISTANT_DATA_CHANGED_EVENT, onDataChanged);
  });

  it("shows an all-day event on the day it occupies with its availability", async () => {
    const user = userEvent.setup();
    mockedApi.send.mockResolvedValue({
      ...preview,
      command_name: "events.create",
      proposals: [{
        ...preview.proposals[0],
        action: "events.create",
        changes: [{
          field: "event",
          before: null,
          after: {
            title: "Fictional planning day",
            start_date: "2026-12-25",
            end_date: "2026-12-26",
            all_day: true,
            blocks_time: true,
          },
        }],
      }],
    });
    render(<AssistantWorkspace />);
    await user.type(screen.getByLabelText("Ask Aria"), "add a fictional planning day{Enter}");
    expect(await screen.findByText("Dec 25, 2026 · All day")).toBeInTheDocument();
    expect(screen.getByText("Busy · blocks time")).toBeInTheDocument();
    expect(screen.queryByText(/Dec 26/)).not.toBeInTheDocument();
  });

  it("renders clarification without a confirmation action", async () => {
    const user = userEvent.setup();
    mockedApi.send.mockResolvedValue({
      ...preview,
      status: "needs_clarification",
      proposals: [],
      confirmation: null,
      clarification: {
        field: "title",
        question: "What should the task be called?",
        reason: "A task title is required.",
        options: [],
        allow_free_text: true,
      },
      display_summary: "I need a task title before I can prepare that change.",
    });

    render(<AssistantWorkspace />);
    await user.type(screen.getByLabelText("Ask Aria"), "add a task{Enter}");

    expect(await screen.findByText("What should the task be called?")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Matching tasks" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and save" })).not.toBeInTheDocument();
    expect(mockedApi.confirm).not.toHaveBeenCalled();
  });

  it("shows warnings and both values of a proposed update before confirmation", async () => {
    const user = userEvent.setup();
    mockedApi.send.mockResolvedValue({
      ...preview,
      command_name: "tasks.complete",
      warnings: [
        { code: "fictional_warning", severity: "warning", message: "Review the completion date." },
      ],
      proposals: [{
        ...preview.proposals[0],
        action: "tasks.complete",
        changes: [{ field: "is_completed", before: false, after: true }],
      }],
    });

    render(<AssistantWorkspace />);
    await user.type(screen.getByLabelText("Ask Aria"), "complete task #7{Enter}");

    const warnings = await screen.findByRole("list", { name: "Result warnings" });
    expect(within(warnings).getByText("Review the completion date.")).toBeInTheDocument();
    expect(screen.getByText("Before").nextElementSibling).toHaveTextContent("false");
    expect(screen.getByText("After").nextElementSibling).toHaveTextContent("true");
    expect(screen.getByRole("button", { name: "Confirm and save" })).toBeEnabled();
    expect(mockedApi.confirm).not.toHaveBeenCalled();
  });

  it("lets the user draft an exact completion command from matching tasks", async () => {
    const user = userEvent.setup();
    mockedApi.send
      .mockResolvedValueOnce({
        ...preview,
        command_name: "tasks.complete",
        status: "needs_clarification",
        proposals: [],
        confirmation: null,
        clarification: {
          field: "task_id",
          question: "More than one task has that title. Which task ID should I complete?",
          reason: "Aria found two matching tasks.",
          options: [
            { value: "7", label: "Review fictional brief (task #7)" },
            { value: "12", label: "Review fictional brief (task #12)" },
          ],
          allow_free_text: true,
        },
      })
      .mockResolvedValueOnce({ ...preview, command_name: "tasks.complete" });

    render(<AssistantWorkspace />);
    const input = screen.getByRole("textbox", { name: "Ask Aria" });
    await user.type(input, "complete task: Review fictional brief{Enter}");

    const choices = within(await screen.findByRole("list", { name: "Matching tasks" }));
    expect(choices.getByRole("button", { name: /task #7/ })).toBeInTheDocument();
    await user.click(choices.getByRole("button", { name: /task #12/ }));

    expect(input).toHaveValue("complete task #12");
    expect(input).toHaveFocus();
    expect(mockedApi.send).toHaveBeenCalledOnce();
    await user.keyboard("{Enter}");

    expect(mockedApi.send).toHaveBeenLastCalledWith("complete task #12");
    expect(await screen.findByRole("button", { name: "Confirm and save" })).toBeInTheDocument();
    expect(mockedApi.confirm).not.toHaveBeenCalled();
  });
});
