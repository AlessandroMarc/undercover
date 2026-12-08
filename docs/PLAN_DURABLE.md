# Plan: durable state

This plan builds `docs/DURABLE.md`: the payout rules in the backend with a payout tool for the claim agent, every claim traced in Langfuse, our records on Supabase, and a claim agent that waits for a handler's sign-off and carries on after a restart. It follows `docs/TECH_STACK.md`, `docs/CODE_STANDARDS.md`, `docs/PROCESS.md` and `docs/BRAND.md`. `docs/PLAN.md` and `docs/PLAN_HARNESS.md` are finished plans and stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief.

I read the lab, `labs/week2day1.ipynb` and `labs/week2day1_payout.py`. The graph follows the lab's shape: a `TypedDict` state with `add_messages`, an `agent` node and a `tools` node, an `approval` node that calls `interrupt()`, a separate `pay` node, conditional edges, `PostgresSaver`, one thread for each piece of work, `durability="sync"` and `Command(resume=...)`. Where I differ from the lab, because the brief says so, decision 2 says why.

## How the pieces fit

```
dashboard (React) --/api--> backend (FastAPI + SQLAlchemy Core) --> Supabase Postgres, schema `undercover`
                                 |                                   ^   our tables + LangGraph's checkpoints
                                 | after a sign-off is saved         |
                                 v                                   |
                          agent service (FastAPI, :8002) --resume--> claim agent graph (LangGraph, sync PostgresSaver)
                                                                       ^
        uv run -m agent.work: carries on stopped claims, then runs the queue agent (create_agent)
                                                                       |
                  every claim's graph --> Langfuse (one session for each claim thread)
```

- The backend still owns every business rule and all our records. The claim agent reaches it only through `agent/api.py`. Only the checkpointer talks to Postgres from the agent, and it holds only LangGraph's own tables.
- The claim agent is a graph: `agent` (model with tools), `tools`, `check` (reads the claim back from the backend), `approval` (`interrupt()`) and `pay`. The queue agent stays on `create_agent`.
- Two processes run the graph: the command line (`uv run -m agent.work`, which also runs the queue agent) and the agent's service (resumes one claim when the backend says it was signed off). Both build the same graph from the same module.
- The tests build the graph on LangGraph's in-memory checkpointer and a stub model, and the backend on SQLite. A "restart" in a test is a new graph on the same checkpointer.

## Decisions to review

These are my choices where the brief is silent. Tell me if you want any different before I implement.

1. **`decided` means finished.** An approval stays `in_progress` after the decision until the payment is made, and then it is `decided`. A decline or a refer is `decided` at once. A payout over the limit is `awaiting_signoff`, and after the sign-off it is `in_progress` again until paid. This gives one rule for finding work that was stopped: a claim that is `in_progress` and has a saved thread.
2. **The decision stays a tool; the graph reads it back.** The lab records the decision in a structured-output node. The brief takes only `pay_claim` away from the claim agent and says refusals go back to the model, and a repeated `decide_claim` call after a restart is the case the brief's rule 6 is for. So `decide_claim` stays a tool and the `check` node reads the claim from the backend. No decision means the claim fails. A decision of approve goes to `approval` when the backend's claim status is `awaiting_signoff` and to `pay` otherwise. The graph never compares an amount with the limit.
3. **What counts as a repeat.** A second `decide_claim` with the same decision and the same payout, and a second `pay_claim` for the same amount on a paid claim, return the claim and change nothing. The first explanation stays. A different decision or amount is still refused with a 409. `pay_claim` now returns the claim, as `decide_claim` does.
4. **The payment records the sign-off.** The payments table gets `signed_off_by` and `signed_off_on`, copied from the claim when the payment is made, and empty when no sign-off was needed. The claim keeps its own sign-off, which the dashboard shows today.
5. **Threads follow attempts.** The backend returns `attempts` on a claim. The thread is `CLM-1002-1`, the claim and its attempt. Resuming never calls `start_claim`, so the attempt does not change. A claim that fails with an error goes back to the queue, its next attempt has a new thread, and the old thread is deleted from the checkpointer. The Langfuse session is the thread id, which names the claim and its thread, and each trace also carries the claim id in its metadata, so a retry is easy to find next to the first attempt.
6. **An error after the decision does not restart the claim.** `fail_claim` refuses a claim that has a decision, with a 409, so a claim can never start afresh and decide twice. If the graph raises after the decision (for example a payment that could not reach the backend), the claim stays `in_progress`, the thread is kept, and the next run resumes it. A claim with no decision fails as today.
7. **Ctrl-C no longer fails a claim.** Today `run_queue` sends claims that were in progress back to the queue in a `finally`. That would count a stop as an attempt, so it goes. A stop is `KeyboardInterrupt` or a kill, which the claim-level `except Exception` does not catch.
8. **A stopped queue run is continued.** The backend remembers which claims a run has taken (a `take_claim` operation on a run). The next `run_queue` finds the latest run that is still `running`, carries on with its claims, then lets the queue agent use the cap that is left, with the run's to-do list in its task, and finishes that same run. Two runs started at once would confuse this. I have not guarded against it.
9. **Carrying on happens at the start of every queue run**, not for a named claim, and not when the service starts. It resumes every `in_progress` claim: a thread waiting at the approval whose claim now has a sign-off, a thread stopped partway, or a claim with no thread yet (stopped just after it started), which begins on the thread of its current attempt. Two processes resuming one claim at the same moment are made harmless by the backend's rule in decision 3, not prevented.
10. **The payout operation works on the agent's own claim.** `POST /api/claims/{claim_id}/payout-calculation` takes the benefit, the lines and `paid_by_others`, all required, and uses the claim's own policy. The rules move from `labs/week2day1_payout.py` into `backend/payout_rules.py` with the same logic. The plan limits, the add-ons and the deductible rule come from the database, and the approval limit and the meal allowance come from the settings, so `data/company.json` is their only source. The lab's file stays for the notebooks. The backend's line has no defaults, because the API has no optional inputs, and the agent's tool describes each field for the model, as the lab does.
11. **Environment.** `uv run --env-file .env` stops with an error when `.env` is missing (I tried it), so `npm run dev` goes through a small `scripts/with-env.mjs` that loads `.env` if it is there. It works on Windows. The agent's `harness.py` already calls `load_dotenv`, which would put `DATABASE_URL` and the Langfuse keys into the test process of anyone with a `.env`, so the Python tests delete those variables first, and the end-to-end servers set `DATABASE_URL` to an empty string.
12. **Connections.** The backend's pool is at most 4. Each agent process (the command line and the service) has a pool of at most 3, because the graph works one claim at a time. The worst case is 10, under the 12 the brief allows. Supabase already shows one `postgres` connection that is not ours.
13. **Reseeding.** The backend gets `npm run seed`, which drops the `undercover` schema and loads `data/` again. It never touches `public` or `lab`. Stop `npm run dev` first, because the checkpoint tables go with the schema and come back when the agent next starts. On SQLite, deleting the file still works. The schema changes in several phases, so I reseed after each one.
14. **Row level security.** Supabase's advisor reports row level security off on the five tables in your `lab` schema. Only `public` is exposed to Supabase's web API by default, so those tables are not reachable that way unless you exposed `lab`. Our `undercover` schema stays unexposed and the app connects as `postgres`. I will not turn row level security on without your say-so, and I will not change `lab`.
15. **A line for `docs/CODE_STANDARDS.md`.** Rule 12 names three parts of the agent. The brief calls the service a fourth, and the graph replaces the middleware. I will add one sentence to rule 12 saying so, and nothing else in that file. Tell me if you would rather I left the file alone.
16. **Left out.** Rejecting a held payout (the brief says it comes later), tracing the queue agent itself (every claim is traced), and the service catching up at start. `uv run -m agent` in the brief is `uv run -m agent.work` in this repo, which `npm run agent` runs, and I keep that name.

## Phase 1: The payout rules and a payout tool

Backend and the claim agent's tools. No new framework.

- `backend/payout_rules.py`: the rules from the lab as plain functions, with the plan data, add-ons, approval limit and meal allowance passed in. No database, no HTTP. `backend/payouts.py` is the router for the area, with `work_out_payout`. `backend/models.py` gets the line, the request and the response (the calculation steps, the payout and `needs_sign_off`).
- `backend/seed.py` stores the add-ons, the deductible rule and the meal allowance from `data/plans.json` and `data/company.json`, next to the approval limit.
- `agent/api.py` gets `work_out_payout`. `agent/tools.py` gets `calculate_payout`, which takes the claim from `ClaimContext`, and the lab's descriptions of each line kind. `backend/instructions_claim.md` says, as a goal, that the payout comes from the payout tool. It still says the agent pays; Phase 5 changes that.
- `pyproject.toml`: `sqlalchemy` and `langgraph` become direct dependencies, and `psycopg[binary]` becomes `psycopg[binary,pool]`. `langfuse` is already there. `sqlalchemy` is only in the `server` group today, so `uv sync` does not install it.

Success criteria:

- [x] `uv run pytest backend -q` passes, with tests worked out by hand from `data/plans.json`: a per-item limit on baggage, electronics with and without the electronics add-on, the cash cap, hotel nights for two travelers, meals without receipts for a delay of more than a day, `paid_by_others`, the deductible only on the benefits that have one, a payout cut to the benefit's maximum and to the trip cost, and nothing left to pay.
- [x] A payout above the limit in `data/company.json` returns `needs_sign_off` true, and one at the limit returns false. A test changes the setting in the database and sees the answer change.
- [x] An unknown claim returns 404 and an unknown benefit returns 422.
- [x] I start the backend and call the operation with `curl` for CLM-1001, and the response is the calculation, the payout and the flag.
- [x] `uv run pytest agent -q` passes: the tool calls the operation for its own claim only (it has no `claim_id` argument), and returns the backend's refusal as text.
- [x] The contract tests still pass: every operation has an `operation_id` and a one-line docstring, and none has an optional input, the new request's lines included.
- [x] Structure: `backend/payout_rules.py` imports no web or database module, no other backend module defines a limit, a cap or an allowance that is also in `data/`, and the only module in `agent/` that knows the payout path is `api.py` (the existing test).
- [x] `npm run check:python` passes.

## Phase 2: Tracing in Langfuse

The agent only. The keys are in `.env`; nothing is traced when they are absent.

- `agent/harness.py` gets `trace_config(thread_id, claim_id)`, which returns the Langfuse `CallbackHandler` and the `langfuse_session_id` and `claim_id` metadata when `LANGFUSE_PUBLIC_KEY` is set, and nothing otherwise, and `flush_traces()`. `harness.stream` merges it into the config it already builds. It knows nothing about claims beyond the two strings it is given.
- `workflows.run_claim` passes the claim's thread id. `agent/work.py` flushes at the end.
- The Python tests delete the Langfuse and database variables before each test (a `conftest.py` fixture).

Success criteria:

- [x] `uv run pytest agent -q` passes, with a stand-in for the handler class (no network): with the keys set, the config holds the handler and the session id equals the thread id, and with them unset the config is empty.
- [x] With `.env` moved out of the way, `npm run check:python` passes and makes no call to Langfuse.
- [x] Live, after deleting `backend/undercover.db`: `npm run dev`, then `npm run agent -- --limit 5`. Through Langfuse's API (`/api/public/sessions` and `/api/public/traces`, with the keys from `.env`, never printed), each claim the run worked has a session named after its thread, with traces in it, and a trace's metadata names the claim.
- [x] Structure: `harness.py` has no claim-specific code, and only `harness.py` imports `langfuse`.
- [x] `npm run check:python` passes.

## Phase 3: Our records on Supabase

The backend's database, on SQLAlchemy Core.

- `backend/db.py` builds one engine for each URL: SQLite from `UNDERCOVER_DB`, or Postgres from `DATABASE_URL` when it is set. For Postgres it changes the URL to the `psycopg` driver, sets `search_path=undercover` on the connection, creates the schema, and uses a pool of at most 4 with no overflow. The tables are SQLAlchemy `Table` objects in one place, with the same columns as today. Timestamps stay as ISO text, so both databases hold the same values.
- Every router and `common.py` use Core. Queries that only SQLite has go: `json_extract` (the customer name is read in Python), `INSERT OR REPLACE` (delete then insert) and `lastrowid` (`returning`). The sections search uses `lower(...) LIKE` through Core. A request gets a connection from the engine, and a write commits explicitly before it returns.
- `backend/seed.py` uses Core too, and has a reset for `npm run seed`, which drops and recreates the `undercover` schema on Postgres. `npm run dev:backend` goes through `scripts/with-env.mjs`.
- The tests set `UNDERCOVER_DB` and never `DATABASE_URL`.

Success criteria:

- [x] `uv run pytest backend agent -q` passes on SQLite with no network. A test builds the engine for a Postgres URL without connecting and checks the driver, the pool size, the overflow and the `search_path` option.
- [x] Every existing backend and agent test passes unchanged, apart from the helpers that opened a `sqlite3` connection.
- [x] `npm run seed` loads Supabase. Through the Supabase MCP server: the `undercover` schema has the tables, `claims` has 25 rows all `waiting`, `sections` has 26, and `lab` and `public` are untouched.
- [x] `npm run dev` on Supabase: `GET /api/claims` returns 25 claims, a claim walked through start, steps and decision with `curl` persists after I restart the backend, and `npm run seed` brings the queue back to 25 waiting claims.
- [x] With `.env` moved out of the way and `DATABASE_URL` unset, the backend uses SQLite, and `npm run e2e` passes on its own database.
- [x] While the backend serves requests, Supabase shows at most 4 connections from it (`pg_stat_activity`, through the MCP server).
- [x] Structure: only `backend/db.py` builds an engine or mentions `sqlite`, `DATABASE_URL` or a schema name; no router module contains a literal SQL string (a test searches for `SELECT ` and `INSERT `); statuses still come from the named constants.
- [x] `npm run check:python` passes.

## Phase 4: A sign-off no longer pays, and nothing happens twice

Backend rules, the dashboard and the end-to-end tests, including the first part of the notification.

- `claims.py`: `decide_claim` leaves an approval at or under the limit `in_progress`, and a repeat (decision 3) returns the claim. `pay_claim` returns the claim, sets `decided`, copies the sign-off onto the payment, and treats a repeat as done. It still blocks a payout over the limit with no sign-off. `sign_off_claim` records the handler and the time and sets `in_progress`, and no longer pays. `fail_claim` refuses a claim that has a decision. `Claim` returns `attempts` and the payment's sign-off.
- `backend/agent_client.py`: the one module that knows the agent service (the `UNDERCOVER_AGENT` address, default `http://127.0.0.1:8002`, and the path `/claims/{claim_id}/resume`). A sign-off saves, commits, then asks it from a background task with a short timeout. A failure is logged, and the sign-off stands.
- The agent's `workflows.work_claim` pays an unpaid approval that is `in_progress` where it paid a `decided` one before. Phase 5 removes this.
- Dashboard: `types.ts` and the claim page follow the new shape. An approved claim that is `in_progress` shows that it is waiting for its payment, not "Not paid yet", and the payment shows who signed off and when.
- `e2e/`: a stand-in for the agent's service on port 8003 (a small `.mjs` that records the calls it gets), started with the backend as `UNDERCOVER_AGENT`. The sign-off test checks the claim is `in_progress` with the sign-off and no payment, and that the stand-in got one call. The test that used to see "Paid $1,250.00" after the sign-off now plays the agent's part and pays through the API.

Success criteria:

- [x] `uv run pytest backend -q` passes, with a test for each of these: an approval of $420 is `in_progress` and pays to `decided` with no sign-off recorded on the payment; $1,250 is `awaiting_signoff` and a payment returns 409 with no payment row; the sign-off sets `in_progress`, records the handler and time, and makes no payment; a payment after the sign-off succeeds and records the handler and time; a second identical decision returns the claim and keeps the first explanation; a different decision or payout returns 409; a second identical payment returns the claim and one payment row exists; a payment of another amount returns 409; a sign-off on a claim that is not waiting returns 409 and an unknown handler 404.
- [x] `fail_claim` on a claim with a decision returns 409 and changes nothing.
- [x] The notification happens after the commit: a test's stand-in reads the claim from a second connection when it is called and finds the sign-off. It is not called for a refused sign-off. It runs once for a good one. When it raises, the sign-off still returns 200 and stands.
- [x] `npm run check:ts` passes, with unit tests for an approved `in_progress` claim, a signed-off claim and a paid claim.
- [x] I open an `awaiting_signoff` claim and a signed-off `in_progress` claim in the browser with the Playwright MCP server, in light and dark mode, and check the text and badges against `docs/BRAND.md`.
- [x] `npm run e2e` passes with the stand-in on 8003, and does not reach the agent service on 8002.
- [x] Reseeded locally and on Supabase after the schema change.
- [x] Structure: only `backend/agent_client.py` contains `httpx` or a URL in the backend (a test searches for it), and statuses and step kinds still have one definition each.
- [x] `npm run check` passes in full.

## Phase 5: The claim agent as a graph

The agent. A claim can pause for a sign-off and carry on after a stop, in one process.

- `agent/graph.py`: `ClaimState` (messages, the claim id, the model calls so far, the decision and payout read back, and the handler who signed off), the five nodes, the edges and `build_graph(llm, checkpointer)`. The `agent` node counts its model calls in the state, so the limit of 30 holds across a restart, and raises when it is reached. The model has `with_retry` for transient provider errors, in place of the retry middleware. The nodes record the steps they make through `agent/steps.py`, which takes `steps_from` out of `workflows.py` so the graph and the queue printer share it.
- `agent/tools.py`: `pay_claim` is removed from `CLAIM_TOOLS`. `agent/api.py` keeps `pay_claim`, which the `pay` node calls. The graph's context is `ClaimContext`, which is not saved and is passed on every call, so a tool still can only touch its own claim.
- `agent/harness.py`: `checkpointer()` opens a pool of at most 3 connections to `DATABASE_URL` (with `autocommit`, `prepare_threshold=0`, `dict_row` and `search_path=undercover` as in the lab) and runs `setup()`. It stops with a clear message when `DATABASE_URL` is not set. The queue agent is still built with `create_agent`.
- `agent/workflows.py`: `work_claim(claim_id, graph)` starts the claim, runs the graph on thread `CLM-1002-<attempts>` with `durability="sync"`, and puts failures right as decisions 5 and 6 say. `continue_claim` resumes a claim (a `Command(resume=...)` for a thread at the approval whose claim has a sign-off, `invoke(None)` for one stopped partway, a new run for one with no thread). `release_stuck` and the pay-after step go.
- `backend/instructions_claim.md`: the agent no longer pays. It records its decision, and the system pays an approval, after a handler's sign-off when the payout is over the limit.

Success criteria:

- [x] `uv run pytest agent -q` passes on the stub model and the in-memory checkpointer, with no network, and each of these has a test:
  - [x] Under the limit: the graph decides, pays and ends with the claim `decided`, one payment, and steps for each node's work.
  - [x] Over the limit: the graph stops at the approval, the claim is `awaiting_signoff`, no payment exists, `get_state(...).next` is `approval`, and the interrupt holds the claim and the payout.
  - [x] Sign-off: after the backend's sign-off, `continue_claim` resumes the same thread, the claim is paid once with the handler and time on the payment, and the stub model is not called again.
  - [x] Stopped partway: a stub that raises a `BaseException` after the first tool call, then a new graph on the same checkpointer and `continue_claim`, ends with the same thread, `attempts` still 1, and one decision, and the model replies after the stop are the ones that were left.
  - [x] Stopped between recording the decision and the checkpoint: the tools node runs again, `decide_claim` repeats, and there is still one decision.
  - [x] A claim that fails with an error: the claim goes back to `waiting` with `attempts` 1, its thread is deleted, and the next `work_claim` runs a new thread, `CLM-...-2`. After a second failure it is `needs_handler`.
  - [x] An error after the decision: the claim stays `in_progress`, keeps its thread and its decision, and `continue_claim` finishes it without a second decision.
  - [x] The model call limit: the 31st call raises and the claim fails. A transient error from the model is retried, with the delay set to zero in the test.
  - [x] A model that ends without a decision fails the claim. A decline and a refer end at `check` with no payment.
- [x] The claim agent has no `pay_claim` tool, no tool takes a claim id from the model, and `graph.py` contains no number or comparison with the limit (a test searches for `1000`, `limit` and `payout >`).
- [x] Live, on Supabase after reseeding: `npm run agent -- CLM-1001` works one claim under the limit on `deepseek/deepseek-v4.1-flash`, `undercover.checkpoints` has rows for thread `CLM-1001-1`, and the claim is `decided` with one payment.
- [x] Structure: `graph.py` imports `tools`, `api` and `steps` and nothing from `workflows`; `workflows.py` imports `graph`, `harness` and `api`; `harness.py` imports nothing from the agent; no module but `api.py` has a URL or an `httpx` call; no second place builds a thread id (one function).
- [x] `npm run check:python` passes.

## Phase 6: The agent's service and carrying on

The agent's second entry point and the run that finishes what was stopped.

- `agent/service.py`: a small FastAPI app. `POST /claims/{claim_id}/resume` checks the claim is `in_progress` with a sign-off, answers at once, and resumes the claim in a background task, then flushes the traces. Any other claim gets a 409. `make_app(open_graph)` builds the app so tests use their own graph; the module's `app` uses the real one, built once at startup and closed at shutdown.
- `agent/workflows.py`: `carry_on(graph)` resumes every `in_progress` claim, and `run_queue` calls it first, then continues the latest `running` run as decision 8 says. `agent/api.py` and the backend's runs get `take_claim`, and a run returns the claims it has taken. `work_claim` (the queue agent's tool) records each claim it takes.
- `agent/work.py`: the queue run uses `carry_on`. A named claim that is `in_progress` is resumed in place of started.
- `package.json`: `dev:agent` runs `uv run -m uvicorn agent.service:app --port 8002 --reload --reload-dir agent` through `scripts/with-env.mjs`, and `dev` starts it beside the backend and the dashboard. `seed` runs the reset.
- The Windows rule: every script is a `node` or `uv run` command, with no shell syntax, no environment assignment in the command and no POSIX paths.

Success criteria:

- [ ] `uv run pytest agent -q` passes, with a test for each of these:
  - [ ] The service: a sign-off on a held claim, posted to the service on a test graph, pays the claim once with the handler and time. A claim that was not signed off, or not `in_progress`, returns 409 and changes nothing. A second post after the payment changes nothing.
  - [ ] Carrying on: a claim signed off while the agent was away is resumed and paid by the next `run_queue`, before the queue agent runs. A claim stopped partway is finished by it without a new attempt.
  - [ ] A stopped queue run: a run with a cap of 3, one claim taken and stopped, is continued by the next `run_queue` as the same run, with the to-do list in the task, the claim carried on first, a cap of 2 left for the queue agent, and a finished run at the end with one decision and one payment for each claim.
  - [ ] Ctrl-C leaves a claim `in_progress`, not failed, and its attempts unchanged.
- [ ] `uv run pytest backend -q` passes for `take_claim` (a claim is recorded once, an unknown run returns 404, a run that is over returns 409) and the run's claim list.
- [ ] `npm run dev` starts three processes, the agent service answers on `http://127.0.0.1:8002`, and I stop and start it with `.env` present and absent. With `.env` absent the backend uses SQLite and the service says plainly that it needs `DATABASE_URL`.
- [ ] A test reads `package.json` and checks that every script that `npm run dev` starts begins with `node`, `uv run` or `vite`, and has none of `&&`, `$` or `=` before its command.
- [ ] Structure: `service.py` holds routes only and calls `workflows`; the backend does not import the agent and the agent does not import the backend (a test searches for it); there is one function that resumes a claim, used by `carry_on`, the service and the command line.
- [ ] `npm run check` passes in full.

## Phase 7: Documents and the live run

- `docs/SPEC.md`: the section on working the queue now says that an approved claim waits for a handler's sign-off when it is over the limit, that the agent picks it up when the sign-off is saved and pays it, that a stopped claim carries on from where it got to, and that nothing is decided or paid twice. Its Rules are left alone.
- `docs/TECH_STACK.md`: Supabase with SQLAlchemy Core and the `undercover` schema, SQLite for the tests, the claim agent as a LangGraph graph with the synchronous Postgres checkpointer, the agent's service, Langfuse, and the payout operation. `docs/PROCESS.md`: `npm run dev` starts three processes, `npm run seed`, and that checks run without `.env`. `docs/STATUS.md`: what is built, the new operations and states, how to run, reseed and kill-test. `docs/CODE_STANDARDS.md`: the sentence in decision 15, if you agree.
- A review of the whole change against `docs/CODE_STANDARDS.md`, module by module, with a search for repeated strings and URLs and a list of what each module imports.

Success criteria:

- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md` and `docs/STATUS.md` describe the product as it now is, `docs/SPEC.md`'s Rules are unchanged (`git diff` shows it), and every box in this plan is ticked.
- [ ] `npm run check` is green with `.env` moved out of the way, so it needs no Supabase, Langfuse or OpenRouter, and I put `.env` back afterwards.
- [ ] After `npm run seed` on Supabase, `npm run agent -- --limit 5` on the default model works five claims. A claim over the limit waits for a sign-off. Through the Playwright MCP server, I sign it off on the dashboard, and it shows as paid within five seconds with the handler and the time. Through the Supabase MCP server, its checkpoint thread is the same one from before the sign-off.
- [ ] Killed run: I start another run on a reseeded database and stop it after a claim's first steps appear on the dashboard. The next `npm run agent -- --limit 5` carries on with the same thread, the attempts are unchanged, the claim has one decision, and the stopped run is finished as the same run.
- [ ] Sign-off while the agent is away: with the service stopped, I sign off a held claim, the sign-off stands, and the next `npm run agent` run pays it first.
- [ ] During the live runs I sample `pg_stat_activity` through the Supabase MCP server for connections whose user is `postgres`, and the highest count is 12 or fewer.
- [ ] Through Langfuse's API, the held claim's session has traces from before and after the sign-off.
- [ ] No claim from the live runs has more than one decision or one payment, and none is left `in_progress` that I did not stop on purpose.
- [ ] I report what the structure review found, what each live run cost, and what the agent decided, without comparing it to the handlers' decisions, which needs your say-so since it means opening `data/evals/`.
- [ ] `git status` is clean after the final commit, no commit used `--no-verify`, and nothing was pushed.

## After the plan is approved

Each phase is built with tests, every criterion is checked, the boxes above are ticked, `docs/STATUS.md` is updated and the phase is committed with the pre-commit hook passing. For every live run with the real model I reseed first and cap the run at five claims. I create no AWS resources, and on Supabase I only touch the `undercover` schema. When Phase 7 is done I run `npm run check` and report the results.
