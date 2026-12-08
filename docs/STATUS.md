# Status

The pilot from `docs/SPEC.md` is built, in the five phases of `docs/PLAN.md`, the harness from `docs/HARNESS.md` is built on top of it, in the six phases of `docs/PLAN_HARNESS.md`, and the durable state from `docs/DURABLE.md` after that, in the seven phases of `docs/PLAN_DURABLE.md`: the payout rules and tracing, Supabase, sign-off that waits for the agent, the claim agent as a graph, the agent's service and carrying on.

## What is built

- `backend/`: FastAPI on SQLAlchemy Core, with a router for each area: `claims.py`, `runs.py`, `documents.py`, `payouts.py` and `reference.py`, and `common.py` for what they share. `db.py` holds the tables and the engine: SQLite for the tests and local work, or Supabase's Postgres when `DATABASE_URL` is in the environment, with all our tables in the `undercover` schema (at most 4 connections). On startup it seeds the database from `data/` (claims, policies, customers, plans, handlers, the $1,000 approval limit) and stores the policy wording and the claims manual as numbered sections. It never reads `data/evals/` or `data/security/`. It keeps runs, each with a cap, a status, a summary, a to-do list and the claims it has taken (`take_claim`, stored in `run_claims` so claims taken at the same moment are all kept).
- `agent/`: the queue agent on `create_agent`, and the claim agent as a hand-written LangGraph graph.
  - `api.py`: every call to the backend and its base URL. Nothing else in `agent/` knows a URL.
  - `tools.py`: all the tools. The claim agent's tools (including `calculate_payout`, no `pay_claim`) work on the claim in its `ClaimContext`, so it cannot act on another claim. The queue agent's tools (`list_waiting_claims`, `work_claim`, `write_todos`, `finish_run`) share a `RunContext`.
  - `graph.py`: the claim graph. Nodes `agent` (model call, counted in the state, at most 30), `tools`, `check` (reads the claim back), `approval` (`interrupt()` until a handler signs off, only when the backend says it needs one) and `pay`. The graph knows nothing of the limit. `steps.py` turns messages into the steps on the claim page.
  - `harness.py`: the model, its retries, `build_agent` and `stream` for the queue agent, `checkpointer()` (the Postgres checkpointer on `DATABASE_URL`, a pool of at most 3 connections, schema `undercover`) and Langfuse tracing.
  - `workflows.py`: `work_claim` (starts a claim and runs the graph on thread `CLM-1002-<attempts>` with `durability="sync"`; an error before a decision puts the claim back in the queue and deletes its thread, and to `needs_handler` on the second failure; an error after the decision leaves it `in_progress`), `continue_claim` (resumes a thread at the approval once signed off, or one stopped partway) and `run_queue`.
  - `service.py`: the agent's service, routes only. `POST /claims/{claim_id}/resume` takes a claim that is `in_progress` with a sign-off (409 otherwise), answers 202 and resumes it in a background task through `workflows.continue_claim`. It needs `DATABASE_URL` and says so with a 503 when it is missing.
  - `work.py`: the command line. A named claim that is `in_progress` is resumed in place of started.
  - `carry_on` in `workflows.py` resumes every `in_progress` claim, and `run_queue` calls it first, then continues the latest run that is still `running` (its cap, its claims and to-do list) in place of starting another.
- `dashboard/`: React, Vite and TypeScript, in the style of `docs/BRAND.md`, in light and dark mode. The queue (`#/`) with the latest run's to-do list and summary, a claim page (`#/claims/CLM-1001`) with the decision, reasons, the sections read, agent steps and a sign-off action, and the instructions for both agents, read only (`#/instructions`). Pages refresh every few seconds.
- `e2e/`: Playwright tests of the queue, the run's to-do list, a claim under $1,000, a payout over $1,000, the sections read, a claim left for a handler and the instructions. They play the agents' part through the API, so no model is called.

## How a claim moves

`waiting`, then `in_progress` when the agent starts, then `decided` for a decline or a refer. An approval stays `in_progress` until it is paid and then it is `decided`, and an approval over $1,000 is `awaiting_signoff` until a handler signs off with `sign_off_claim`, which records the handler and the time, makes the claim `in_progress` again and tells the agent's service (`backend/agent_client.py`, at `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`) once the sign-off is saved. The sign-off stands if the service cannot be reached. `pay_claim` refuses with a 409 for a payout over $1,000 until it is signed off, and the payment records who signed off and when. A repeat of a decision (same decision and payout) or of a payment (same amount) returns the claim and changes nothing, and a different one is a 409. A claim with no decision that fails goes back to `waiting` with `fail_claim`, and after a second attempt to `needs_handler`, which the agent does not touch again. `fail_claim` refuses a claim that has a decision. Payments are simulated rows; no money moves.

## API operations

`health`, `list_claims`, `get_claim`, `start_claim`, `fail_claim`, `list_steps`, `add_step`, `decide_claim`, `pay_claim` (returns the claim), `sign_off_claim`, `work_out_payout` (the payout rules in `backend/payout_rules.py`, run on a claim's own policy), `get_policy`, `get_customer` (name and history only), `get_plan`, `list_sections`, `get_section`, `search_sections`, `get_instructions` (`queue` or `claim`), `list_handlers`, `start_run`, `get_run`, `update_todos`, `take_claim`, `finish_run`, `get_latest_run`. The OpenAPI schema is at `/docs` while the backend runs.

## Run

- `uv sync` and `npm install` once. Put `OPENROUTER_API_KEY` in `.env`.
- `npm run dev` starts the backend on port 8000, the agent's service on port 8002 (`UNDERCOVER_AGENT` is its address, which the backend calls after each sign-off) and the dashboard at http://localhost:5173. Without `.env` the backend uses SQLite and the service tells you it needs `DATABASE_URL`.
- `npm run agent -- --limit 5` runs the queue agent on at most five waiting claims, which is the trial run. `npm run agent` works every waiting claim, after carrying on with any claim left in progress and any run that was stopped (which keeps its own cap), and `npm run agent -- CLM-1001` works one named claim without the queue agent. The backend must be running. Set `MODEL_NAME` (for example `openrouter/free`) to use another model than `deepseek/deepseek-v4.1-flash`.
- The database is Supabase when `DATABASE_URL` (the session pooler string) is in `.env`, which `npm run dev` passes to the backend through `scripts/with-env.mjs`. Without it the backend uses `backend/undercover.db` (`UNDERCOVER_DB` points elsewhere), made on first start. `npm run seed` drops the `undercover` schema and loads `data/` again, and a schema change needs it. On SQLite, deleting the file does the same. The tests and the end-to-end tests never use Supabase. Reseed and cap the run before a live trial.
- To see work survive a stop, start `npm run agent -- --limit 5`, kill it once a claim's first steps show on the dashboard, and run it again: the claim carries on from the same thread (`CLM-1001-1`) with the same attempts, and the stopped run is finished as the same run. A claim signed off while the service is stopped is paid first by the next `npm run agent`.
- With `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` in `.env`, each claim agent run is traced in a Langfuse session named after the claim's thread. Read the traces back with `GET /api/public/v2/observations` (Langfuse removed the older sessions and traces endpoints).
- `npm run check` runs every check. The end-to-end tests use ports 8100 and 5273 and a temporary database, so they do not disturb a running `npm run dev`.

## Not built, as the spec says

Sign-in, real payments, messages to customers, and scoring the agent against `data/evals/`.

## Code structure

`docs/CODE_STANDARDS.md` has the structure rules, and a test (`test_only_the_api_module_knows_the_backend`) keeps URLs out of every agent module but `agent/api.py`. The agents' instructions state a goal, the resources and the hard rules, and are not step-by-step scripts. The dashboard's `types.ts` still mirrors the backend's models by hand, so a change to a model needs the same change there.
