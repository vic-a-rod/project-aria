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
            estimated_minutes: 30,
            category: "Personal",
            importance: 3,
            due_date: null,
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
    expect(within(result!).getByText(/changes saved local data/i)).toBeInTheDocument();
    expect(within(result!).getByText("Review fictional brief")).toBeInTheDocument();
    expect(within(result!).getByText("30 min")).toBeInTheDocument();
    expect(within(result!).getByText("Personal")).toBeInTheDocument();
    expect(within(result!).getByText("Needed")).toBeInTheDocument();
    expect(within(result!).queryByText(/"estimated_minutes"/)).not.toBeInTheDocument();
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

  it("shows the same due date, duration, and category before and after a school task is saved", async () => {
    const user = userEvent.setup();
    const task = {
      title: "Review fictional lab notes",
      due_date: "2040-12-05",
      estimated_minutes: 300,
      category: "Education",
      importance: 4,
    };
    mockedApi.send.mockResolvedValue({
      ...preview,
      proposals: [{
        ...preview.proposals[0],
        changes: [{ field: "task", before: null, after: task }],
      }],
    });
    mockedApi.confirm.mockResolvedValue({
      ...completed,
      data: { task: { ...task, id: 18 } },
      display_summary: "Saved the fictional school task.",
    });

    render(<AssistantWorkspace />);
    await user.type(
      screen.getByRole("textbox", { name: "Ask Aria" }),
      "add a school task: Review fictional lab notes due 12/05, estimated 5 hours, importance Required{Enter}",
    );
    const button = await screen.findByRole("button", { name: "Confirm and save" });
    const expectTaskDetails = () => {
      const result = within(screen.getByText("Aria", { selector: ".assistant-result-heading span" })
        .closest<HTMLElement>(".assistant-result")!);
      expect(result.getByText("12/05 (2040)")).toBeInTheDocument();
      expect(result.getByText("300 min")).toBeInTheDocument();
      expect(result.getByText("Education")).toBeInTheDocument();
      expect(result.getByText("Required", { exact: true })).toBeInTheDocument();
    };
    expectTaskDetails();
    expect(mockedApi.confirm).not.toHaveBeenCalled();
    await user.click(button);
    expect(await screen.findByText("Saved the fictional school task.")).toBeInTheDocument();
    expect(mockedApi.confirm).toHaveBeenCalledWith(preview.confirmation);
    expectTaskDetails();
  });

  it.each([
    {
      event: {
        title: "Fictional workshop",
        kind: "event",
        all_day: true,
        start_date: "2040-03-09",
        end_date: "2040-03-11",
        location: "",
        blocks_time: true,
      },
      labels: ["Date", "All day", "Event", "Blocks availability"],
    },
    {
      event: {
        title: "Fictional appointment",
        kind: "appointment",
        all_day: false,
        start_at: "2040-03-09T17:00:00Z",
        end_at: "2040-03-10T06:00:00Z",
        time_zone: "UTC",
        location: "Fictional library",
        blocks_time: false,
      },
      labels: ["Starts", "Ends", "Appointment", "Fictional library", "Does not block availability"],
    },
  ])("shows readable event details before and after confirmation ($event.title)", async ({
    event,
    labels,
  }) => {
    const user = userEvent.setup();
    const eventProposal = {
      ...preview.proposals[0],
      action: "events.create",
      changes: [{ field: "event", before: null, after: event }],
    };
    mockedApi.send.mockResolvedValue({
      ...preview,
      command_name: "events.create",
      proposals: [eventProposal],
      display_summary: "Ready to create the fictional event.",
    });
    mockedApi.confirm.mockResolvedValue({
      ...completed,
      command_name: "events.create",
      data: { event: { ...event, id: 7 } },
      display_summary: "The fictional event was saved.",
    });

    render(<AssistantWorkspace />);
    await user.type(screen.getByRole("textbox", { name: "Ask Aria" }), "add a fictional event{Enter}");

    const confirmation = await screen.findByRole("button", { name: "Confirm and save" });
    expect(mockedApi.confirm).not.toHaveBeenCalled();
    function expectEventFields() {
      expect(screen.getByText(event.title)).toBeInTheDocument();
      for (const label of labels) expect(screen.getByText(label)).toBeInTheDocument();
      if (event.all_day) {
        expect(screen.getByText("03/09 – 03/10")).toBeInTheDocument();
        expect(screen.queryByText("Location")).not.toBeInTheDocument();
      } else {
        expect(screen.getByText(/03\/09 · .*UTC/)).toBeInTheDocument();
        expect(screen.getByText(/03\/10 · .*UTC/)).toBeInTheDocument();
        expect(screen.getByText("Location")).toBeInTheDocument();
      }
      expect(screen.getByText("2040")).toBeInTheDocument();
      expect(screen.queryByText(/"all_day"|"blocks_time"|"start_at"/)).not.toBeInTheDocument();
    }

    expectEventFields();
    await user.click(confirmation);
    expect(await screen.findByText("The fictional event was saved.")).toBeInTheDocument();
    expect(mockedApi.confirm).toHaveBeenCalledWith(preview.confirmation);
    expectEventFields();
  });

  it("keeps the model draft with a year reply until the event is ready to confirm", async () => {
    const user = userEvent.setup();
    const request = "add event: Fictional workshop on 01-15";
    const modelDraft = {
      operation: "events.create",
      title: "Fictional workshop",
      start_date: "01-15",
    };
    const event = {
      title: "Fictional workshop",
      kind: "event",
      all_day: true,
      start_date: "2041-01-15",
      end_date: "2041-01-16",
      blocks_time: true,
    };
    const proposedEvent = {
      ...preview.proposals[0],
      action: "events.create",
      changes: [{ field: "event", before: null, after: event }],
    };
    mockedApi.send
      .mockResolvedValueOnce({
        ...preview,
        command_name: "events.create",
        status: "needs_clarification",
        proposals: [],
        confirmation: null,
        data: { request_text: request, model_draft: modelDraft },
        clarification: {
          field: "year",
          question: "What year should I use for 01/15?",
          reason: "The date needs a year before Aria can prepare a preview.",
          options: [],
          allow_free_text: true,
        },
      })
      .mockResolvedValueOnce({
        ...preview,
        command_name: "events.create",
        proposals: [proposedEvent],
      });

    render(<AssistantWorkspace />);
    const input = screen.getByRole("textbox", { name: "Ask Aria" });
    await user.type(input, `${request}{Enter}`);
    expect(await screen.findByText("What year should I use for 01/15?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm and save" })).not.toBeInTheDocument();

    await user.type(input, "2041{Enter}");
    expect(mockedApi.send).toHaveBeenLastCalledWith("2041", {
      request_text: request,
      field: "year",
      draft: modelDraft,
    });
    expect(await screen.findByRole("button", { name: "Confirm and save" })).toBeInTheDocument();
    expect(screen.getByText("01/15")).toBeInTheDocument();
    expect(screen.getByText("Year").nextElementSibling).toHaveTextContent("2041");
    expect(mockedApi.confirm).not.toHaveBeenCalled();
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

    await user.click(screen.getByRole("button", { name: "Start a new request" }));
    const input = screen.getByRole("textbox", { name: "Ask Aria" });
    expect(input).toHaveFocus();
    await user.type(input, "show my tasks{Enter}");
    expect(mockedApi.send).toHaveBeenLastCalledWith("show my tasks");
  });

  it("keeps the original event request through successive clarification answers", async () => {
    const user = userEvent.setup();
    const needsTitle: AssistantResult = {
      ...preview,
      command_name: "events.create",
      status: "needs_clarification",
      proposals: [],
      confirmation: null,
      data: { request_text: "add an event" },
      clarification: {
        field: "title",
        question: "What should the event be called?",
        reason: "An event title is required.",
        options: [],
        allow_free_text: true,
      },
    };
    const needsDate: AssistantResult = {
      ...needsTitle,
      data: { request_text: "add event: Fictional workshop" },
      clarification: {
        ...needsTitle.clarification!,
        field: "start_date",
        question: "What date is the event?",
      },
    };
    mockedApi.send
      .mockResolvedValueOnce(needsTitle)
      .mockResolvedValueOnce(needsDate)
      .mockRejectedValueOnce(new Error("Invalid date"))
      .mockResolvedValueOnce({ ...preview, command_name: "events.create" });

    render(<AssistantWorkspace />);
    const input = screen.getByRole("textbox", { name: "Ask Aria" });
    await user.type(input, "add an event{Enter}");
    expect(await screen.findByText("What should the event be called?")).toBeInTheDocument();

    await user.type(input, "Fictional workshop{Enter}");
    expect(await screen.findByText("What date is the event?")).toBeInTheDocument();
    expect(mockedApi.send).toHaveBeenLastCalledWith("Fictional workshop", {
      request_text: "add an event",
      field: "title",
    });

    await user.type(input, "tomorrow{Enter}");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    await user.type(input, "2040-03-09{Enter}");
    expect(await screen.findByRole("button", { name: "Confirm and save" })).toBeInTheDocument();
    expect(mockedApi.send).toHaveBeenLastCalledWith("2040-03-09", {
      request_text: "add event: Fictional workshop",
      field: "start_date",
    });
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
