// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { agentAutomationService } from "@/services/agentAutomationService";
import { ApiError } from "@/services/api";
import type {
  AgentAutomationProposalData,
  UpdateAutomationProposalPayload,
} from "@/types/agentAutomation";
import AutomationProposalMessage from "@/features/agentAutomation/components/AutomationProposalMessage";
import { publishAutomationConfirmation } from "@/features/agentAutomation/confirmationEvent";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { id?: number }) =>
      options?.id ? `${key} ${options.id}` : key,
    i18n: { language: "en" },
  }),
}));
vi.mock(
  "@/features/agentAutomation/components/AutomationProposalEditor",
  () => ({
    default: ({
      open,
      onSave,
    }: {
      open: boolean;
      onSave: (payload: UpdateAutomationProposalPayload) => void;
    }) =>
      open ? (
        <button onClick={() => onSave({ schedule_trigger: futureTrigger })}>
          Save new time
        </button>
      ) : null,
  })
);

it("updates only the matching card and refreshes the list for a valid task receipt", () => {
  const proposal = { proposal_id: 13, executable: true };
  const refresh = vi.fn();
  window.addEventListener("automationListUpdated", refresh);
  try {
    const { rerender } = render(
      <AutomationProposalMessage proposal={proposal} />
    );
    const createButton = () =>
      screen.queryByRole("button", { name: "agentAutomation.proposal.create" });
    expect(createButton()).toBeInTheDocument();

    act(() => publishAutomationConfirmation('{"proposal_id":13,"task_id":0}'));
    expect(createButton()).toBeInTheDocument();
    expect(refresh).not.toHaveBeenCalled();

    act(() => publishAutomationConfirmation('{"proposal_id":14,"task_id":21}'));
    expect(createButton()).toBeInTheDocument();

    act(() => publishAutomationConfirmation('{"proposal_id":13,"task_id":27}'));
    expect(
      screen.getByText("agentAutomation.proposal.confirmed 27")
    ).toBeInTheDocument();
    expect(createButton()).not.toBeInTheDocument();
    expect(refresh).toHaveBeenCalledTimes(2);

    rerender(<AutomationProposalMessage proposal={{ ...proposal }} />);
    expect(
      screen.getByText("agentAutomation.proposal.confirmed 27")
    ).toBeInTheDocument();
  } finally {
    window.removeEventListener("automationListUpdated", refresh);
  }
});

const start = Date.parse("2030-01-01T10:05:00+08:00");
const trigger = {
  mode: "ONCE",
  rule_type: "AT",
  timezone: "Asia/Shanghai",
  start_at: "2030-01-01T10:05:00+08:00",
} as const;
const futureTrigger = {
  ...trigger,
  start_at: new Date(start + 600_000).toISOString(),
};
const draft: AgentAutomationProposalData = {
  proposal_id: 13,
  executable: true,
  expires_at: new Date(start + 86_100_000).toISOString(),
  task: {
    title: "Reminder",
    instruction: "Drink water",
    schedule_trigger: trigger,
  },
};
const create = () =>
  screen.getByRole("button", { name: "agentAutomation.proposal.create" });

afterEach(() => vi.useRealTimers());

it("disables a late confirmation at the deadline and allows a corrected draft", async () => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
  vi.setSystemTime(start - 300_000);
  const confirm = vi
    .spyOn(agentAutomationService, "confirmProposal")
    .mockResolvedValue({ task_id: 42 } as Awaited<
      ReturnType<typeof agentAutomationService.confirmProposal>
    >);
  const update = vi
    .spyOn(agentAutomationService, "updateProposal")
    .mockResolvedValue({
      ...draft,
      task: { ...draft.task, schedule_trigger: futureTrigger },
    });
  render(<AutomationProposalMessage proposal={draft} />);
  act(() => vi.advanceTimersByTime(299_999));
  expect(create()).toBeEnabled();
  act(() => vi.advanceTimersByTime(1));
  expect(create()).toBeDisabled();
  expect(
    screen.getByText("agentAutomation.proposal.timePassed")
  ).toBeInTheDocument();
  act(() => vi.advanceTimersByTime(60_000));
  fireEvent.click(create());
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "agentAutomation.proposal.editTime" })
  );
  await act(async () => {
    fireEvent.click(screen.getByText("Save new time"));
  });
  expect(update).toHaveBeenCalledWith(13, { schedule_trigger: futureTrigger });
  expect(screen.getByText("Drink water")).toBeInTheDocument();
  expect(screen.queryByText("agentAutomation.proposal.timePassed")).toBeNull();
  expect(create()).toBeEnabled();
  await act(async () => {
    fireEvent.click(create());
  });
  expect(confirm).toHaveBeenCalledExactlyOnceWith(13);
  expect(
    screen.getByText("agentAutomation.proposal.confirmed 42")
  ).toBeInTheDocument();
});

it("rechecks a delayed click before timers run", () => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
  vi.setSystemTime(start - 1000);
  const confirm = vi.spyOn(agentAutomationService, "confirmProposal");
  render(<AutomationProposalMessage proposal={draft} />);
  vi.setSystemTime(start + 60_000);
  fireEvent.click(create());
  expect(confirm).not.toHaveBeenCalled();
  expect(create()).toBeDisabled();
});

it("keeps the server deadline visible when the browser clock lags", async () => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
  vi.setSystemTime(start - 1000);
  vi.spyOn(agentAutomationService, "confirmProposal").mockRejectedValue(
    new ApiError("AUTOMATION_SCHEDULE_INVALID", "internal", {
      reason: "EXECUTION_TIME_PASSED",
    })
  );
  render(<AutomationProposalMessage proposal={draft} />);
  await act(async () => {
    fireEvent.click(create());
  });
  expect(create()).toBeDisabled();
  expect(
    screen.getByText("agentAutomation.proposal.timePassed")
  ).toBeInTheDocument();
});

it("restores past drafts, exempts recurring and confirmed tasks and prioritizes draft expiry", () => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
  vi.setSystemTime(start + 60_000);
  const { rerender } = render(<AutomationProposalMessage proposal={draft} />);
  expect(create()).toBeDisabled();
  rerender(
    <AutomationProposalMessage
      proposal={{
        ...draft,
        task: {
          schedule_trigger: {
            ...trigger,
            mode: "RECURRING",
            rule_type: "INTERVAL",
            interval_seconds: 600,
          },
        },
      }}
    />
  );
  expect(create()).toBeEnabled();
  rerender(
    <AutomationProposalMessage proposal={{ ...draft, confirmed_task_id: 42 }} />
  );
  expect(screen.queryByText("agentAutomation.proposal.timePassed")).toBeNull();
  rerender(<AutomationProposalMessage proposal={draft} />);
  vi.setSystemTime(start + 86_100_000);
  rerender(<AutomationProposalMessage proposal={{ ...draft }} />);
  expect(
    screen.getByText("agentAutomation.errors.proposalExpired")
  ).toBeInTheDocument();
  expect(screen.queryByText("agentAutomation.proposal.editTime")).toBeNull();
  expect(create()).toBeDisabled();
});
