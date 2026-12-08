import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ClaimPage } from "./ClaimPage";
import {
  approvedUnpaid,
  awaitingSignOff,
  claim,
  claimRoutes,
  decided,
  readSteps,
  signedOff,
  stubApi,
} from "./test-utils";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows a waiting claim in full with no decision yet", async () => {
  stubApi({ ...claimRoutes(claim), "GET /api/claims/CLM-1001/steps": [] });
  render(<ClaimPage claimId="CLM-1001" />);

  expect(await screen.findByText("Hotel receipt")).toBeDefined();
  expect(
    screen.getByText(/The agent has not decided this claim yet/),
  ).toBeDefined();
  expect(screen.getByText(/No steps yet/)).toBeDefined();
  expect(
    screen.getByText("My flight was canceled and I stayed the night."),
  ).toBeDefined();
  expect(screen.getByText("$245.00")).toBeDefined();
  expect(await screen.findByText("Electronics Plus")).toBeDefined();
  expect(screen.getAllByText("Jun 18, 2026")).toHaveLength(2);
  expect(screen.getByText("CLM-0412")).toBeDefined();
  expect(screen.getByText("Waiting")).toBeDefined();
});

it("shows a decided claim with its reasons, payment and steps", async () => {
  stubApi(claimRoutes(decided));
  render(<ClaimPage claimId="CLM-1001" />);

  expect(await screen.findByText("3. Trip Delay")).toBeDefined();
  expect(await screen.findByText("CLM-0412")).toBeDefined();
  expect(
    screen.getByText("The delay was long enough and the receipts agree."),
  ).toBeDefined();
  expect(screen.getAllByText("Approved")).toHaveLength(2);
  expect(
    screen.getByText("Paid $340.00 on Nov 4, 2026, 2:30 PM."),
  ).toBeDefined();
  expect(screen.getByText("get_claim(claim_id='CLM-1001')")).toBeDefined();
  expect(screen.getByText("I have what I need.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("lets a handler sign off a payout over the limit", async () => {
  stubApi(claimRoutes(awaitingSignOff));
  render(<ClaimPage claimId="CLM-1001" />);

  const button = await screen.findByRole("button", { name: "Sign off" });
  expect(screen.getByText("Needs sign-off")).toBeDefined();
  expect(screen.getByText(/waits for a handler's sign-off/)).toBeDefined();
  expect((button as HTMLButtonElement).disabled).toBe(true);

  await screen.findByRole("option", { name: "Marcus Oyelaran" });
  fireEvent.change(screen.getByLabelText("Handler"), {
    target: { value: "HND-02" },
  });
  expect((button as HTMLButtonElement).disabled).toBe(false);

  stubApi({
    ...claimRoutes(signedOff),
    "POST /api/claims/CLM-1001/sign-off": signedOff,
  });
  fireEvent.click(button);

  expect(
    await screen.findByText(
      "Signed off by Marcus Oyelaran on Nov 4, 2026, 3:00 PM.",
    ),
  ).toBeDefined();
});

it("sends the chosen handler when signing off", async () => {
  const fetchMock = stubApi({
    ...claimRoutes(awaitingSignOff),
    "POST /api/claims/CLM-1001/sign-off": awaitingSignOff,
  });
  render(<ClaimPage claimId="CLM-1001" />);
  await screen.findByRole("option", { name: "Dana Whitfield" });
  fireEvent.change(screen.getByLabelText("Handler"), {
    target: { value: "HND-01" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));

  await waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/claims/CLM-1001/sign-off",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ handler_id: "HND-01" }),
      }),
    );
  });
});

it("says what happened when a sign-off fails", async () => {
  stubApi(claimRoutes(awaitingSignOff));
  render(<ClaimPage claimId="CLM-1001" />);
  await screen.findByRole("option", { name: "Dana Whitfield" });
  fireEvent.change(screen.getByLabelText("Handler"), {
    target: { value: "HND-01" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "We could not record the sign-off. Try again.",
  );
});

it("copies the claim ID", async () => {
  stubApi(claimRoutes(claim));
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  render(<ClaimPage claimId="CLM-1001" />);

  fireEvent.click(screen.getByRole("button", { name: "Copy ID" }));
  expect(await screen.findByRole("button", { name: "Copied" })).toBeDefined();
  expect(writeText).toHaveBeenCalledWith("CLM-1001");
});

it("says what happened when the claim does not exist", async () => {
  stubApi({});
  render(<ClaimPage claimId="CLM-0000" />);
  expect((await screen.findByRole("alert")).textContent).toContain(
    "We could not load this claim.",
  );
});

it("loads the policy and the customer once, not on every render", async () => {
  const fetchMock = stubApi(claimRoutes(decided));
  render(<ClaimPage claimId="CLM-1001" />);
  await screen.findByText("CLM-0412");
  await new Promise((resolve) => setTimeout(resolve, 300));

  const requested = (path: string) =>
    fetchMock.mock.calls.filter(([url]) => url === path).length;
  expect(requested("/api/policies/POL-2001")).toBe(1);
  expect(requested("/api/customers/CUS-3001")).toBe(1);
  expect(requested("/api/handlers")).toBeLessThanOrEqual(1);
});

it("lists each section the agent read once, and every read in the steps", async () => {
  stubApi({
    ...claimRoutes(claim),
    "GET /api/claims/CLM-1001/steps": readSteps.slice(0, 2),
  });
  render(<ClaimPage claimId="CLM-1001" />);
  expect(await screen.findByText("Sections read")).toBeDefined();
  expect(
    screen.getAllByText("Claims manual, 10. Meals without receipts"),
  ).toHaveLength(3);
});

it("says nothing was read yet", async () => {
  stubApi({ ...claimRoutes(claim), "GET /api/claims/CLM-1001/steps": [] });
  render(<ClaimPage claimId="CLM-1001" />);
  expect(await screen.findByText(/None yet\./)).toBeDefined();
});

it("shows why a claim was left for a handler", async () => {
  stubApi({
    ...claimRoutes({ ...claim, status: "needs_handler" }),
    "GET /api/claims/CLM-1001/steps": readSteps,
  });
  render(<ClaimPage claimId="CLM-1001" />);
  expect(
    await screen.findByText(
      /could not finish this claim.*Attempt 2 failed: TimeoutError\./,
    ),
  ).toBeDefined();
});

it("shows an approved claim that is waiting for its payment", async () => {
  stubApi(claimRoutes(approvedUnpaid));
  render(<ClaimPage claimId="CLM-1001" />);

  expect(
    await screen.findByText("The payment has not been made yet."),
  ).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("shows a signed-off claim as in progress until the agent pays it", async () => {
  stubApi(claimRoutes(signedOff));
  render(<ClaimPage claimId="CLM-1001" />);

  expect(
    await screen.findByText(
      "Signed off by Marcus Oyelaran on Nov 4, 2026, 3:00 PM.",
    ),
  ).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.getByText("The payment has not been made yet.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});
