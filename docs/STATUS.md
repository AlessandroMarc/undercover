# Status

The pilot from `docs/SPEC.md` is built, in the five phases of `docs/PLAN.md`, and the harness from `docs/HARNESS.md` is built on top of it, in the six phases of `docs/PLAN_HARNESS.md`.

## What is built

- `backend/`: FastAPI and SQLite. On startup it seeds the database from `data/` (claims, policies, customers, plans, handlers, the $1,000 approval limit) and stores the policy wording and the claims manual as numbered sections. It never reads `data/evals/` or `data/security/`. It keeps runs, each with a cap, a status, a summary and a to-do list.
- `agent/`: two agents on `create_agent`.
  - The claim agent, `run(claim_id, thread_id)`. A fresh one works each claim. It fetches its instructions from `GET /api/instructions/claim`, lists, searches and reads sections of the wording and the manual, and decides. Each tool call, result and message is posted back to the claim as a step, and a section it reads is a `read` step. Model retries and a call limit keep it from hanging.
  - The queue agent, `run_queue(limit, thread_id)`. It lists the waiting claims, writes a to-do list, hands each claim to `work_claim`, and closes the run with `finish_run`. It cannot decide or pay. `work_claim` (in `agent/harness.py`) runs a fresh claim agent and returns one line from what the backend recorded. A claim with no decision after a failure goes back to `waiting`, and to `needs_handler` on its second failure. A claim already decided is never run again, and an unpaid approval of $1,000 or less is paid once. `work_claim` refuses claims past the run's cap, and `finish_run` refuses while a claim the run took is still waiting or in progress, or while the cap is not used up and other claims wait.
- `dashboard/`: React, Vite and TypeScript, in the style of `docs/BRAND.md`, in light and dark mode. The queue (`#/`) with the latest run's to-do list and summary, a claim page (`#/claims/CLM-1001`) with the decision, reasons, the sections read, agent steps and a sign-off action, and the instructions for both agents, read only (`#/instructions`). Pages refresh every few seconds.
- `e2e/`: Playwright tests of the queue, the run's to-do list, a claim under $1,000, a payout over $1,000, the sections read, a claim left for a handler and the instructions. They play the agents' part through the API, so no model is called.

## How a claim moves

`waiting`, then `in_progress` when the agent starts, then `decided`, or `awaiting_signoff` when it approves a payout over $1,000. `pay_claim` refuses with a 409 for such a payout until a handler signs off with `sign_off_claim`, which records the handler and releases the payment. A claim that fails goes back to `waiting` with `fail_claim`, and after a second attempt to `needs_handler`, which the agent does not touch again. Payments are simulated rows; no money moves.

## API operations

`health`, `list_claims`, `get_claim`, `start_claim`, `fail_claim`, `list_steps`, `add_step`, `decide_claim`, `pay_claim`, `sign_off_claim`, `get_policy`, `get_customer` (name and history only), `get_plan`, `list_sections`, `get_section`, `search_sections`, `get_instructions` (`queue` or `claim`), `list_handlers`, `start_run`, `update_todos`, `finish_run`, `get_latest_run`. The OpenAPI schema is at `/docs` while the backend runs.

## Run

- `uv sync` and `npm install` once. Put `OPENROUTER_API_KEY` in `.env`.
- `npm run dev` starts the backend on port 8000 and the dashboard at http://localhost:5173.
- `npm run agent -- --limit 5` runs the queue agent on at most five waiting claims, which is the trial run. `npm run agent` works every waiting claim, and `npm run agent -- CLM-1001` works one named claim without the queue agent. The backend must be running. Set `MODEL_NAME` (for example `openrouter/free`) to use another model than `deepseek/deepseek-v4.1-flash`.
- The database is `backend/undercover.db`, made on first start. Delete the file to reset the queue, which is also needed after a schema change. `UNDERCOVER_DB` points elsewhere. Reseed and cap the run before a live trial.
- `npm run check` runs every check. The end-to-end tests use ports 8100 and 5273 and a temporary database, so they do not disturb a running `npm run dev`.

## Not built, as the spec says

Sign-in, real payments, messages to customers, and scoring the agent against `data/evals/`.
