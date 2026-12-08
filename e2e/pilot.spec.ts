import { expect, test, type APIRequestContext } from "@playwright/test";

const AGENT_STAND_IN = "http://127.0.0.1:8003/resumed";

async function post(
  request: APIRequestContext,
  path: string,
  data: Record<string, unknown>,
) {
  return request.post(`/api/claims/${path}`, { data });
}

async function decide(
  request: APIRequestContext,
  claimId: string,
  payout: number,
  section: string,
) {
  await post(request, `${claimId}/start`, {});
  await post(request, `${claimId}/steps`, {
    kind: "tool_call",
    text: `get_claim(claim_id='${claimId}')`,
  });
  await post(request, `${claimId}/steps`, {
    kind: "message",
    text: "The claim is covered.",
  });
  await post(request, `${claimId}/decision`, {
    decision: "approve",
    payout,
    explanation: `Covered under section ${section}.`,
    policy_section: section,
  });
}

test("the queue shows 25 claims and a claim moving", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(page.getByText("25 claims")).toBeVisible();
  const row = page.getByRole("row", { name: /CLM-1010/ });
  await expect(row.getByText("Waiting")).toBeVisible();

  await post(request, "CLM-1010/start", {});
  await expect(row.getByText("In progress")).toBeVisible({ timeout: 10_000 });
});

test("a claim under $1,000 shows its decision, reasons, payment and steps", async ({
  page,
  request,
}) => {
  await decide(request, "CLM-1001", 420, "3. Trip Delay");
  await post(request, "CLM-1001/payment", { amount: 420 });

  await page.goto("/#/claims/CLM-1001");
  await expect(
    page.getByRole("heading", { name: "Claim CLM-1001" }),
  ).toBeVisible();
  await expect(page.getByText("Approved").first()).toBeVisible();
  await expect(page.getByText("$420.00").first()).toBeVisible();
  await expect(
    page.getByText("Covered under section 3. Trip Delay."),
  ).toBeVisible();
  await expect(page.getByText("get_claim(claim_id='CLM-1001')")).toBeVisible();
  await expect(page.getByText("The claim is covered.")).toBeVisible();
  await expect(page.getByText(/^Paid \$420\.00 on/)).toBeVisible();
});

test("a sign-off waits for the agent to pay, and the agent is told", async ({
  page,
  request,
}) => {
  await decide(request, "CLM-1002", 1250, "5. Baggage and Personal Effects");

  const blocked = await post(request, "CLM-1002/payment", { amount: 1250 });
  expect(blocked.status()).toBe(409);

  await page.goto("/#/claims/CLM-1002");
  await expect(page.getByText("Needs sign-off")).toBeVisible();
  await page.getByLabel("Handler").selectOption({ label: "Priya Raman" });
  await page.getByRole("button", { name: "Sign off" }).click();

  await expect(page.getByText(/^Signed off by Priya Raman on/)).toBeVisible();
  await expect(page.getByText("In progress").first()).toBeVisible();
  await expect(page.getByText(/^Paid \$/)).toHaveCount(0);
  await expect
    .poll(async () => {
      const response = await request.get(AGENT_STAND_IN);
      return (await response.json()) as string[];
    })
    .toEqual(["CLM-1002"]);

  // The agent pays once it has been told.
  await post(request, "CLM-1002/payment", { amount: 1250 });
  await expect(page.getByText(/^Paid \$1,250\.00 on/)).toBeVisible();
  const claim = await request.get("/api/claims/CLM-1002");
  const paid = (await claim.json()) as {
    status: string;
    payment: { signed_off_by: string };
  };
  expect(paid.status).toBe("decided");
  expect(paid.payment.signed_off_by).toBe("HND-03");
});

test("the instructions are there to read and not to edit", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Agent instructions" }).click();
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.getByRole("textbox")).toHaveCount(0);
});

test("the queue page shows the run's to-do list as it changes", async ({
  page,
  request,
}) => {
  const run = (await (
    await request.post("/api/runs", { data: { cap: 3 } })
  ).json()) as { run_id: number };
  const path = `/api/runs/${String(run.run_id)}`;
  await request.put(`${path}/todos`, {
    data: {
      todos: [
        { content: "CLM-1011 trip delay", status: "in_progress" },
        { content: "CLM-1012 baggage", status: "todo" },
      ],
    },
  });

  await page.goto("/");
  const panel = page.locator("section", { hasText: "Latest run" });
  await expect(panel.getByText("CLM-1011 trip delay")).toBeVisible();
  await expect(panel.getByText("0 of 2 done.")).toBeVisible();

  await request.put(`${path}/todos`, {
    data: {
      todos: [
        { content: "CLM-1011 trip delay", status: "done" },
        { content: "CLM-1012 baggage", status: "left_for_handler" },
      ],
    },
  });
  await expect(panel.getByText("1 of 2 done.")).toBeVisible({
    timeout: 10_000,
  });
  await request.post(`${path}/finish`, {
    data: { status: "finished", summary: "Two claims worked." },
  });
  await expect(panel.getByText("Two claims worked.")).toBeVisible({
    timeout: 10_000,
  });
  await expect(panel.getByText("Finished")).toBeVisible();
});

test("a claim shows the sections the agent read", async ({ page, request }) => {
  await post(request, "CLM-1003/start", {});
  for (const text of [
    "Claims manual, 10. Meals without receipts",
    "Policy wording, 3. Trip Delay",
  ]) {
    await post(request, "CLM-1003/steps", { kind: "read", text });
  }

  await page.goto("/#/claims/CLM-1003");
  const panel = page.locator("section", { hasText: "Sections read" });
  await expect(
    panel.getByText("Claims manual, 10. Meals without receipts"),
  ).toBeVisible();
  await expect(panel.getByText("Policy wording, 3. Trip Delay")).toBeVisible();
});

test("a claim that fails twice is left for a handler", async ({
  page,
  request,
}) => {
  for (const reason of ["timeout", "bad reply"]) {
    await post(request, "CLM-1005/start", {});
    await post(request, "CLM-1005/failure", { reason });
  }
  expect((await post(request, "CLM-1005/start", {})).status()).toBe(409);

  await page.goto("/");
  const row = page.getByRole("row", { name: /CLM-1005/ });
  await expect(row.getByText("Left for a handler")).toBeVisible();

  await page.goto("/#/claims/CLM-1005");
  await expect(
    page.getByText(/could not finish this claim.*Attempt 2 failed: bad reply/),
  ).toBeVisible();
});
