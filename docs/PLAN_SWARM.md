# Plan: a swarm of claim agents and a scoreboard

This plan builds `docs/SWARM.md`: a dispatcher in place of the queue agent, N claim agents at once, problems put right, starting a dispatch from the dashboard, cost and time for every claim, evaluations on the handlers' labelled sets, a scoreboard, the whole run in Langfuse, and GPT-6 Luna by default. It follows `docs/TECH_STACK.md`, `docs/CODE_STANDARDS.md`, `docs/PROCESS.md` and `docs/BRAND.md`. `docs/PLAN.md`, `docs/PLAN_HARNESS.md` and `docs/PLAN_DURABLE.md` are finished plans and stay as they are.

SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief.

I read the lab. The dispatcher follows its shape: a `TypedDict` state with `operator.add` on the results, a `list_claims` node, a `fan_out` edge that returns one `Send` for each claim, a `work_claim` node, `RetryPolicy`, and `max_concurrency` in the config. The measures follow its scoring code (`is_right`, `mistake_cost`, `run_scores`) and the cost comes from `response_metadata["token_usage"]["cost"]` as there. Where I differ, because the brief says so: each claim keeps its own thread and the dispatcher has no checkpointer (the lab runs the whole swarm on one thread); the retry is only for rate limits and timeouts, with an `error_handler` for when the waits run out (the lab retries any error three times); each claim has its own Langfuse session and a run tag (the lab has one trace for the run); and the run's time comes from the run record, with each claim's time summed from its own work (the lab takes the first start to the last finish).

## How the pieces fit

```
dashboard --/api--> backend (FastAPI + SQLAlchemy Core) --> Supabase Postgres, schema `undercover`
   |  Start dispatch / evaluation        |                      our tables + LangGraph's checkpoints
   |                                     | backend/agent_service.py: asks first, writes nothing before
   |                                     v
   |                         agent service (FastAPI, :8002)
   |                           POST /dispatches   POST /evaluations   POST /claims/{id}/resume
   |                           creates the run through the backend, answers at once, works in the background
   |                                     |
   |                                     v
   |                         dispatcher (LangGraph, no model, max_concurrency = N, no checkpointer)
   |                           list_claims --Send per claim--> work_claim (RetryPolicy, error_handler) --> finish_run
   |                                                              |
   |                                       workflows.work_in_run(claim_id, run_id)   <- the only touch point
   |                                                              |
   |                         claim agent graph: one thread and one PostgresSaver for each claim,
   |                         all on the process's shared pool of at most 4 connections
   |                           |-> backend (steps, decision, cost of each model call, time of each stretch)
   |                           |-> Langfuse (a session for each claim, tagged `run-<id>`)
   +--- scoreboard: the backend scores each evaluation from its own records and the answer key
```

- The backend still owns every business rule and all our records, and now also the answer key. The agent reaches the backend only through `agent/api.py`, and never asks for a decision of the handlers.
- A dispatch and an evaluation are both a run: one table, one dispatcher, one claim agent. They differ in where the claims come from (the queue, or copies made for the evaluation) and in what happens to a copy held for sign-off.
- The tests build the claim graph on LangGraph's in-memory checkpointer and a stub model, and the backend on SQLite. The end-to-end tests use a stand-in for the agent's service that plays its part through the backend's API.

## Decisions to review

These are my choices where the brief is silent, plus the places where it and the repo disagree. Tell me if you want any different before I implement.

1. **LangGraph goes from 1.2.12 to 1.2.25.** The brief relies on an `error_handler` that catches a worker whose retries ran out. I tried it on a small graph with no model (`Send` tasks, `RetryPolicy`, a context, `max_concurrency`): on 1.2.12, with several tasks running at once, the exception still leaves `invoke` and would stop the whole dispatch. On 1.2.25 the same graph retries, hands the failure to the handler and finishes the other claims. Phase 2 starts with `uv lock --upgrade-package langgraph` (it moves `langgraph-checkpoint`, `langgraph-prebuilt` and `langgraph-sdk` by a patch version too) and raises the floor in `pyproject.toml`. The whole suite must pass before anything else is built.
2. **"A function in the harness" is `workflows.work_in_run`.** The brief calls the one place where the dispatcher touches the claim agent a function "in the harness". `docs/CODE_STANDARDS.md` rule 12 says `harness.py` knows nothing about claims, and the function carries on or starts a claim, which is a business rule. So it lives in `workflows.py` and the dispatcher receives it as a plain callable in its run context. If you meant `harness.py` literally, rule 12 would have to change.
3. **Where the brief and the repo disagree, I follow the brief's intent.** Rules "10 and 13" of `docs/CODE_STANDARDS.md` are rule 12 (the parts of the agent) and rule 13 (an agent touches only its own work) in this file, so I update those two and leave rule 10 as it is. `e2e/run.spec.ts` does not exist; the run test is in `e2e/pilot.spec.ts`, and the new tests go in `e2e/swarm.spec.ts`. `docs/PROCESS.md` has no five-claim cap to replace, so I add a short paragraph on live runs there. There is no to-do table, only the `runs.todos` column, which goes with the new `runs` table, and the reseed drops the schema anyway. `uv run -m agent` is `uv run -m agent.work` here, as in the last plan.
4. **One `runs` table for dispatches and evaluations.** Columns: `kind`, `status` (`running`, `finished` or `stopped`), `n`, `started_at`, `finished_at`, `model`, `reasoning_effort` and, for an evaluation, `claim_set` and `tiny`. Both kinds record the model and effort, which costs nothing. One run's id is its Langfuse tag (`run-12`). A partial unique index on `status = 'running'` makes "one run at a time" a fact of the database, so two starts at the same moment cannot both win.
5. **A run owns its claims from the moment it exists.** `create_dispatch` picks every `in_progress` and `waiting` claim in the queue, oldest `submitted_on` first, and records them as the run's claims. `create_evaluation` records its copies. The dispatcher's `list_claims` node reads them from the run. So the run panel has its claims at once, "code chooses the claims" is one ordered query, and the next dispatch finishes what a stopped one left. `claims` gets a `submitted_on` column so the order is plain SQL on both databases.
6. **Retries.** The worker's `RetryPolicy` retries `ModelRateLimitError` and `ModelTimeoutError` (from `langchain_core.exceptions`) at most 5 times, waiting 5 s, then 10, 20 and 40, with jitter. The model call keeps its own quick retries (`harness.retrying`) underneath. The model gets a 120 s timeout, as in the lab, because without one a timeout would never happen. The harness function lets those two errors through without settling the claim, so the retry runs the function again, the claim is `in_progress` with a saved thread, and it carries on from its last step as the same attempt. When the waits run out the `error_handler` leaves the claim as it is, and writes one line for the run. The handler catches any error that gets out of the worker, even a backend that cannot be reached, so one bad claim never stops the dispatch.
7. **A failed claim's second try is a loop in the worker.** After a failure the backend has put the claim back to `waiting`, and the worker works it again while the backend says `waiting`. The backend's rule of two attempts ends the loop, so a claim that fails twice is `needs_handler` and the dispatch moves on. I chose this over a second round of `Send` because it keeps the graph to the two nodes the brief names.
8. **A guard for claims already in hand.** `InHand` (a lock and a set of claim ids) is created with the claim agents and shared by the service's resume route and the dispatcher's worker. A worker that finds its claim in hand reports it as skipped. That is how "a dispatch skips a claim the service is already resuming" is kept, without a module-level variable. It covers one process. The command line is another process, and the backend's rule that a repeated decision or payment changes nothing covers that case.
9. **Connections.** Each process has a shared pool of at most 4: the backend (SQLAlchemy) and the agent's service and command line (psycopg). Both pools wait for a connection (300 s) instead of failing on the default 30 s. The agent builds one `PostgresSaver` and one claim graph for each claim run, on that pool, so the savers' locks do not make 25 claims take turns. The worst case is 12 connections with the command line running too, which is the brief's limit. Whether 4 connections in the backend slow 25 agents down is measured in Phase 6, and the report says where the time goes.
10. **Cost and time.** `model_calls` holds one row for each model reply (prompt tokens, completion tokens, OpenRouter's `cost`) and `claim_work` holds one row for each stretch of the graph running on a claim (start and seconds), recorded even when the stretch raised. Both have a nullable `run_id`: a sign-off resume by the service, or `uv run -m agent.work CLM-1001`, is recorded with no run. A claim's time is the sum of its stretches, so a wait at the approval is left out because the graph is not running then. The waits between retries are not claim work and are not counted. A stretch killed with `kill -9` is lost, because nothing is left to record it. A reply with no usage (a free model) records zeros.
11. **Evaluation copies.** A copy's id is `E<run>-<source>`, such as `E12-CLM-1007`, and the same id is written into the copy's record. The copy is a `claims` row with `evaluation_id` set, so `list_claims` and the dispatcher's selection leave it out and the queue's counts never move. Its body comes from the live queue claim (evaluation set) or the held-out table (held-out set). The link to the source claim is kept in `run_claims.source_id`, which no claim operation reads. A copy held for sign-off keeps its status `awaiting_signoff` and its decision, and the worker deletes its thread, which is what "finished and its saved progress cleared" means. A copy that is still `in_progress` when the evaluation stops is left as it is and its thread stays. `get_claim` shows `evaluation_id` to the dashboard, and so to the claim agent, which has no use for it.
12. **The answer key and the measures.** Seeding stores the held-out claims in `held_out_claims` and the handlers' decisions of both sets in `answer_key` (set, claim id, decision, payout, `tiny`). Only `seed.py`, `copies.py` (it reads `tiny`) and `scoreboard.py` name that table, and a test checks it. The measures are pure functions in `scoring.py`, as in the lab. An undecided claim counts as a referral with a payout of 0. `model_cost_per_claim` is the run's model cost over its claims, `seconds_per_claim` is the mean of the claims' summed times, and the time of the whole run is the run's `finished_at` minus `started_at`. A stopped evaluation is scored the same way and marked stopped.
13. **The dispatch summary is built from the records when the run is read.** The counts of approved, declined and referred are by the claim's decision. The lists are by status: payouts waiting for a sign-off, claims left for a handler, claims still in progress. So an approval that waits for sign-off is counted as approved and is also listed as waiting.
14. **Starting and stopping.** The backend's `start_dispatch` and `start_evaluation` ask the service and write nothing first. The service creates the run through the backend and answers `202`, or relays a `409` when a run is going. The backend relays that, and answers `503` with "the agent's service is not running" when the service cannot be reached. A new `stop_runs` operation marks every running run `stopped`. The service calls it when it starts, and in the `finally` of every background run, so a dispatcher that raises can never leave a `running` row that blocks every later start. `npm run dev` starts the backend and the service together, so `api.client()` gets connection retries and the service's startup waits for the backend.
15. **Dashboard.** Model cost is shown to four decimals (`$0.0042`), because `docs/BRAND.md`'s two decimals would show most claims as `$0.00`. Money elsewhere stays as the brand says. Each panel has one primary action. A copy's page has no sign-off form and says it is a copy, and its back link goes to the evaluation.
16. **What goes.** From the agent: `create_agent` and its middleware, `build_agent`, `stream`, `RunContext`, the queue tools, `Todo`, `run_queue`, `carry_on`, `RunFailed`, `uv run -m agent.work` without a claim id and `--limit`. From the backend: `instructions_queue.md`, `update_todos`, `take_claim`, `start_run`, `get_latest_run` and the old run models. From the dashboard: the to-do list and the queue instructions. `backend/agent_client.py` becomes `backend/agent_service.py`, as the brief names it, and keeps `notify_signoff`.
17. **Left out.** Cleaning up the checkpoints of a stopped evaluation's copies, resuming a stopped evaluation, a refusal when a dispatch would have no claims (it finishes at once with a summary of zeros), and sending scores to Langfuse as the lab does.

## Phase 1: The default model, cost and time

The model and the two new records. No dispatcher yet.

- `agent/harness.py`: `DEFAULT_MODEL` is `openai/gpt-6-luna` with `low` effort. `model_settings()` returns the name and the effort as text (`none` when `MODEL_NAME` is set), and `model()` uses it, so the model and the record come from one place. The model gets a 120 s timeout. `usage(reply)` reads OpenRouter's `token_usage` (tokens and `cost`) from a reply.
- `agent/tools.py`: `ClaimContext` gets `run_id` (an `int` or `None`). `agent/graph.py`: the `agent` node records each reply's usage through `api.add_model_call`. `agent/workflows.py`: `run_graph` times each stretch and records it through `api.add_work` in a `finally`; it takes the claim's `ClaimContext`, as do `work_claim` and `continue_claim`.
- `backend/db.py`: tables `model_calls` and `claim_work`. `backend/usage.py`: the router, with `add_model_call` and `add_work` (all inputs required, `run_id` nullable). `backend/models.py` gets their request and response models.

Success criteria:

- [ ] `uv run pytest backend -q` passes, with tests for: a model call stored with its tokens, cost and a run id, and with no run; the same for a stretch of work; an unknown claim returns 404.
- [ ] `uv run pytest agent -q` passes on the stub model: each reply leaves one `model_calls` row with the reply's tokens and cost (the stub's replies carry `response_metadata`), a reply with no usage leaves zeros, and the rows carry the context's run id.
- [ ] Time: a claim worked straight through leaves one `claim_work` row. A claim held for sign-off, then resumed after a pause of 0.3 s, leaves two rows, and their seconds add up to less than the pause. A graph that raises still leaves its row.
- [ ] `model_settings()` gives `openai/gpt-6-luna` and `low` with no `MODEL_NAME`, and the given name and `none` with `MODEL_NAME=openrouter/free`. `model()` is built with `reasoning_effort` low in the first case and unset in the second, and has the 120 s timeout (no network).
- [ ] The contract tests pass for the two new operations: an `operation_id`, a one-line docstring, and no optional input.
- [ ] Structure: only `backend/usage.py` writes `model_calls` and `claim_work`; only `harness.usage` reads `token_usage`; only `api.py` calls the new paths; `harness.py` still has no claim-specific code.
- [ ] `npm run check:python` passes.

## Phase 2: The dispatcher in place of the queue agent

The agent and the backend's runs. The queue agent goes. No dashboard control yet; the work is tested through functions and the API.

- First `uv lock --upgrade-package langgraph` and the floor in `pyproject.toml` (decision 1).
- `agent/dispatcher.py` (new, the fifth part): state `Dispatch` (`run_id`, `claims`, `results` with `operator.add`), the job `Job` (`run_id`, `claim_id`) and `DispatchContext` (`work`, a callable of claim id and run id). Nodes: `list_claims` (reads the run's claims through `api.get_run`), `fan_out` (one `Send` per claim), `work_claim` (calls `context.work`, with `RetryPolicy` and the `error_handler`), and `finish` (calls `api.finish_run`, runs once after every worker). `build_dispatcher(retry=RETRY)` compiles with no checkpointer. It imports `api` and nothing of the claim agent: not `graph`, `tools` or `workflows`.
- `agent/workflows.py`: `work_in_run(claim_id, run_id, agents)` takes the claim from `InHand` or reports it skipped, builds that claim's graph, starts a `waiting` claim or carries on an `in_progress` one, lets `ModelRateLimitError` and `ModelTimeoutError` through, settles other errors as today, and works a claim again while the backend says `waiting` (decision 7). `ClaimAgents` holds `new_graph` (a graph and a saver of its own) and `InHand`. `open_agents()` replaces `open_graph()`. `work_run(run_id, n, agents)` invokes the dispatcher with `max_concurrency=n`. Everything queue-related goes (decision 16).
- `agent/harness.py`: `savers()` opens one pool (4 connections, waits 300 s) and gives a function that makes a `PostgresSaver` on it, built with `functools.partial`. `traced(session_id, tags, **metadata)` puts `langfuse_tags` in the config's metadata, next to the session. `build_agent`, `middleware` and `stream` go.
- `agent/api.py`: `create_dispatch`, `get_run`, `finish_run` and `stop_runs` in place of the run calls the queue agent used. `agent/work.py` works named claims only, one at a time. `agent/service.py`: the resume route uses the claim agents and `InHand`.
- `backend/db.py`: the new `runs` table, `run_claims`, `claims.submitted_on` and the partial unique index; the engine's pool waits 300 s. `backend/runs.py`: `create_dispatch`, `get_run`, `finish_run`, `stop_runs`. `backend/seed.py` no longer loads queue instructions, and `AgentName` is only `claim`.
- Dashboard and `e2e/`: the run panel, `Todo`, the to-do badges and the queue instructions go, and so do their tests.

Success criteria:

- [ ] `uv run pytest backend agent -q` passes on langgraph 1.2.25, with no network, and each of these has a test on the stub model:
  - [ ] Never more than N: ten claims at N=3 with a work function that counts the claims in it at once: the highest count is 3, and it reaches 3.
  - [ ] Order and choice: at N=1 the claims are worked oldest `submitted_on` first; claims `in_progress` and `waiting` are included, and `decided`, `awaiting_signoff` and `needs_handler` are not.
  - [ ] A rate limit: a claim whose model raises `ModelRateLimitError` on its first call carries on after the worker's wait on the same thread, with `attempts` still 1, one decision and one payment, and the dispatch is `finished`. Same for `ModelTimeoutError`.
  - [ ] Retries run out: a claim whose model always times out stays `in_progress` with its thread and `attempts` 1, the other claims are decided, the dispatch is `finished`, and the run's results hold the handler's line. The test uses a retry policy with no wait.
  - [ ] Another error: a claim whose model raises `ValueError` on its first call goes back to `waiting`, is worked again in the same dispatch on a new thread (`attempts` 2) and is decided. A claim that fails both times is `needs_handler` and the dispatch goes on.
  - [ ] A claim the service is resuming (held by `InHand`) is skipped and left as it was.
  - [ ] No claim has two decisions or two payments in any of the above.
- [ ] `uv run pytest backend -q`: `create_dispatch` records the claims in order, a second one while a run is `running` returns 409 and creates no row, `finish_run` finishes once, and `stop_runs` marks every running run `stopped` and changes nothing else.
- [ ] Tags: with the Langfuse keys set and the handler class stood in for (no network), a claim run's config has `langfuse_tags` `["run-<id>"]` and the session id equals the thread id. With no run it has no tag.
- [ ] Connections: with a stand-in for the pool class, `savers()` opens one pool with `max_size` 4 and a wait of at least 60 s, and two calls give two different savers on that one pool. The Postgres engine test shows `pool_size` 4 and `pool_timeout` of at least 60.
- [ ] `uv run -m agent.work` with no claim id stops with a message saying to start a dispatch from the dashboard. A search of the repo finds no `create_agent`, `RunContext`, `write_todos`, `QUEUE_TOOLS` or `instructions_queue`.
- [ ] `npm run check:ts` passes, and with `npm run dev` on SQLite (`.env` moved out of the way) I open the queue page and the instructions page with the Playwright MCP server: no run panel, and only "Working a claim".
- [ ] Structure: `dispatcher.py` imports no module of the claim agent; only `workflows.py` imports both `graph` and `dispatcher`; the dispatcher has no closure over state (the work function arrives in its context); statuses and run kinds come from named constants; `harness.py` has no claim-specific code.
- [ ] `npm run check` passes in full.

## Phase 3: Starting a dispatch from the dashboard

The service's routes, the backend's ask, the summary, the totals and the panel.

- `backend/agent_service.py` (renamed from `agent_client.py`): the one module that knows the agent's service: its address, its paths, `notify_signoff`, and `start_dispatch(n)`. It turns a `409` or `503` from the service into the same error for the dashboard, and a service that cannot be reached into a `503` saying so.
- `backend/runs.py`: `start_dispatch` (`POST /api/dispatches`, N from 1 to 25) and `get_latest_dispatch`. `Run` gets `seconds`, a `summary` built from the records (decision 13) and `usage` (cost, tokens and summed work seconds for that run's rows only, failed attempts included). `backend/usage.py` holds the totals.
- `agent/service.py`: `POST /dispatches` creates the run through `api.create_dispatch` with the model settings, answers `202` with the run id, and works it in the background through `workflows.work_run`, then flushes the traces and calls `stop_runs`. It answers `409` when the backend refuses and `503` when the service has no database. When it starts it calls `stop_runs`. `agent/api.py`: `client()` retries failed connections.
- Dashboard: `DispatchPanel` on the queue page: the number of claim agents (1 to 25, 3 at the start), one primary button "Start dispatch", the latest dispatch's claims with their status, its model cost and time, and, once it is not running, the summary. Errors come from the backend's message. `api.ts`, `types.ts`, `status.ts` (run statuses) and `format.ts` (`formatCost`, `formatSeconds`) get what they need.
- `e2e/agent-standin.ts`: records what it is asked to start and, as the real service does, creates the run through the backend (so a second start meets the backend's 409).

Success criteria:

- [ ] `uv run pytest backend -q`: `start_dispatch` asks the service with N and writes no row before it (checked with a stand-in service that finds the runs table empty); a `409` from the service is a `409`; an unreachable service is a `503` with a plain message; N of 0 and 26 are 422. The summary from the records: a run built by hand with approved, declined and referred claims, an approval awaiting sign-off, a claim left for a handler and one in progress gives the counts and the three lists of decision 13. The usage totals count a failed attempt's rows and leave out rows with another run or none.
- [ ] `uv run pytest agent -q`: the service route answers 202 and the background run finishes the claims on a test graph; a second start while a run is `running` is a 409 with no second run; with no database it is a 503; at startup a `running` run becomes `stopped`; a dispatcher that raises still leaves the run `stopped` and not `running`; the sign-off route still pays once.
- [ ] The service starts before the backend and still marks a running dispatch `stopped` once the backend is up (tried by hand on SQLite).
- [ ] `npm run check:ts` passes, with unit tests for the panel: its form, its refusal and "service not running" messages, the claims with their badges, the summary and the cost and time.
- [ ] I open the queue page with the Playwright MCP server on SQLite with no service running: N starts at 3, the button says "Start dispatch", and starting shows that the agent's service is not running and what to do. I check light and dark mode against `docs/BRAND.md`: one primary action, flat badges, JetBrains Mono for the figures.
- [ ] `npm run e2e` passes, with tests that: start a dispatch from the dashboard with N=5 and find N=5 at the stand-in; see the dispatch's claims and their changing status on the panel; see a second start refused with the backend's message; and, after the test plays the claims through the API and finishes the run, see the summary, the cost and the time.
- [ ] Structure: only `backend/agent_service.py` contains `httpx` or a URL in the backend (the existing test, renamed); `service.py` holds routes only and calls `workflows`; every dashboard call is in `api.ts` and the limits 1, 25 and 3 are named once; the backend and the agent still import nothing of each other.
- [ ] `npm run check` passes in full.

## Phase 4: Evaluations, the records and the run

The copies, the answer key and the service's second route. The scoreboard page comes next.

- `backend/seed.py` is the only reader of `data/evals/`: the held-out claims into `held_out_claims`, and the decisions of both sets into `answer_key`. `backend/db.py`: those tables, `claims.evaluation_id`, `run_claims.source_id`, and `runs.claim_set` and `tiny`.
- `backend/copies.py`: makes an evaluation's copies from the queue's claims or the held-out table, all of them or the `tiny` five, with new ids written into their records. `backend/runs.py`: `create_evaluation` makes the run and its copies in one transaction.
- `backend/claims.py`: `list_claims` leaves copies out; `Claim` returns `evaluation_id`; `sign_off_claim` refuses a copy with a 409.
- `agent/service.py` and `agent/api.py`: `POST /evaluations` (N, set and `tiny`), the same as `/dispatches`. `agent/workflows.py`: after a copy is worked and held at its approval, `work_in_run` deletes its thread. The dispatcher and the claim agent are the same ones.
- Dashboard: a copy's page has no sign-off form, says it is a copy of an evaluation's claim, and links back to the evaluation.

Success criteria:

- [ ] `uv run pytest backend -q`, with these tests:
  - [ ] Seeding: the queue still has 25 claims, `held_out_claims` has 25, `answer_key` has 25 and 25 with 5 and 5 `tiny`, and no operation returns any of it.
  - [ ] `create_evaluation` makes 25, 25, 5 and 5 copies for the four choices, each `waiting`, each with a new id that is also in its record, each body equal to its source apart from the id, and a second create while a run is `running` is a 409.
  - [ ] The queue as it was: `list_claims` returns the same 25 claims with the same statuses before an evaluation, after it was created, and after its copies were worked.
  - [ ] `get_claim` on a copy has the shape of a claim, no decision before it is worked, and nothing from the answer key (its fields are those of `Claim`, and the test compares its JSON with the source claim's apart from the id, status and `evaluation_id`).
  - [ ] A sign-off on a copy is refused with a 409, also when the copy is `awaiting_signoff`.
- [ ] `uv run pytest agent -q`, on the stub model:
  - [ ] An evaluation through the same dispatcher: the copies are worked at N=3 and the run is `finished`. A copy approved over the limit counts as finished, keeps its decision, its thread is gone from the checkpointer, and nothing is paid. A copy approved under the limit is paid.
  - [ ] A dispatch started afterwards does not carry on a copy left `in_progress`, and does not list any copy.
  - [ ] The service's `/evaluations` passes N, the set and `tiny` to the backend and answers 202, answers 409 while a run is going, and the run records the model and the effort (`low` by default, `none` with `MODEL_NAME`).
- [ ] `npm run check:ts` passes, with a claim page test: a copy has no sign-off form and shows its note.
- [ ] With the Playwright MCP server on SQLite: I create an evaluation through the backend's API with `curl`, open one copy's page and see no sign-off form, and the queue page's counts are as before.
- [ ] Structure: only `seed.py` names the files in `data/evals/`, and only `seed.py`, `copies.py` and `scoreboard.py` name `answer_key` (a test searches for both); `data/security/` is still read by nothing; no operation the agent calls returns anything from the answer key; the existing tests that keep the answer key hidden are updated, and not weakened.
- [ ] `npm run check` passes in full.

## Phase 5: The scoreboard

The measures, their operations and the pages.

- `backend/scoring.py`: pure functions, as in the lab, with no database or HTTP: `decision_accuracy`, `accuracy`, the cost of mistakes (named constants for $1,500 and $50), `straight_through`, cost and time per claim. `backend/scoreboard.py`: `start_evaluation` (`POST /api/evaluations`, N from 1 to 25, the set and `tiny`, asking the service as `start_dispatch` does), `list_evaluations` (newest first, each with its measures) and `get_evaluation` (each claim with the handler's decision and payout beside the agent's, its cost, its time, and the cost of its mistake).
- Dashboard: `#/scoreboard` with the form (set, all or `tiny`, and N) and the evaluations, and `#/scoreboard/<id>` with the measures as key figures and a table of the claims. A miss shows a badge with an icon and a label, not only a color, and each claim links to its page. The nav gets "Scoreboard".
- `e2e/swarm.spec.ts`, and the stand-in's evaluation route.

Success criteria:

- [ ] `uv run pytest backend -q`, with these tests:
  - [ ] The measures, worked out by hand: a table of six claims written in the test (right, wrong decision, a right approval with a wrong amount, a wrongful decline, a wrongful approval, a needless referral, and one undecided) gives the exact `decision_accuracy`, `accuracy`, cost of mistakes and straight-through rate worked out on paper in a comment above it. A payout $1 off is still right, and $1.50 off is not.
  - [ ] Through the API: an evaluation of the `tiny` claims is played out with chosen decisions, costs and times, against an answer key the test writes itself for those five claims, and `get_evaluation` and `list_evaluations` return the hand-worked measures, the cost and time per claim, the model cost per claim and the time of the whole run.
  - [ ] A claim the agent did not decide counts as a referral. A stopped evaluation is listed as `stopped`. The list is newest first.
  - [ ] `start_evaluation` asks the service with N, the set and `tiny`, and its `409`, `503` and out-of-range answers are those of `start_dispatch`.
- [ ] The contract tests pass for the new operations, and a test shows that the agent's `api.py` has no call to the scoreboard.
- [ ] `npm run check:ts` passes, with unit tests for the list, the evaluation page, the miss badge and the form.
- [ ] `npm run e2e` passes, with tests that: start an evaluation from the Scoreboard page and find N, the set and `tiny` at the stand-in; see an evaluation the test plays out through the API, with every measure on the list; open it and find its claims with the handler's and the agent's decisions, a link to each copy's page, and a copy's page with no sign-off form; and see the queue's counts unchanged. The assertions use only what the test controls (a referral for every claim, a model cost and a time posted for each copy), so they do not depend on the answer key.
- [ ] With the Playwright MCP server on SQLite and an evaluation made through the API, I check the Scoreboard and an evaluation page in light and dark mode against `docs/BRAND.md`: numbers in JetBrains Mono, aligned right, percents as whole numbers, no outlines, the misses easy to spot.
- [ ] Structure: the measures' constants and formulas are in `scoring.py` and nowhere else (a search for `1500` and `50`); the dashboard has one source for each measure's label and format; `scoreboard.py` is the only router that reads the answer key.
- [ ] `npm run check` passes in full.

## Phase 6: Documents and the live runs

- `docs/SPEC.md`: the sections on working the queue and on what the team needs to see now describe a dispatch (N claim agents at once, the claims it works, the summary, a stopped one finished by the next), the cost and time of every claim, the evaluations and the scoreboard, and the instructions of the claim agent only. Its Rules are left alone.
- `docs/TECH_STACK.md`: the dispatcher, the claim agent's own graph and saver for each claim, the shared pools, GPT-6 Luna, the new tables, the scoreboard and `backend/agent_service.py`. `docs/PROCESS.md`: the live runs of this build in place of a cap on a run, which claims the live runs may work, and that checks need no `.env`. `docs/CODE_STANDARDS.md`: rule 12 gets the dispatcher as a fifth part, rule 13 says the dispatcher reaches the claim agent through one function and the claim agent has no tool to start a run. `docs/STATUS.md`: what is built, the operations, the states, how to run, reseed and kill-test.
- A review of the whole change against `docs/CODE_STANDARDS.md`, module by module, with a search for repeated strings and URLs and a list of what each module imports.
- The live runs, in the order of the brief. I reseed once first and keep to these runs, and I do not edit files in `agent/` while they go, because the service reloads on a change.

Success criteria:

- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` and `docs/STATUS.md` describe the product as it now is, `docs/SPEC.md`'s Rules are unchanged (`git diff` shows it), and every box in this plan is ticked.
- [ ] `npm run check` is green with `.env` moved out of the way, so it needs no Supabase, Langfuse or OpenRouter, and I put `.env` back afterwards.
- [ ] After one `npm run seed` and `npm run dev` on the default model, I start a dispatch at N=3 on the dashboard and stop it partway with `kill -9` on every process listening on port 8002 (`lsof -ti tcp:8002`: the reloader and its worker). `npm run dev` stops the others, and I start it again. The stopped dispatch shows as stopped, and some claims are `in_progress`.
- [ ] A dispatch at N=25 carries on the claims left in progress as the same attempts (same `attempts`, same thread in `undercover.checkpoints`, one decision each) and works the rest with 25 at once. Through the Supabase MCP server, the claims' first start times in `claim_work` are within seconds of each other. The run's time is well under the sum of its claims' times.
- [ ] Comparing claims worked from the start, each takes about as long at N=25 as the claims did at N=3 (the mean of their summed times). If they are slower I report where the time goes (the backend's request time, waits for a connection, OpenRouter's latency from Langfuse), keeping to 4 connections.
- [ ] Claims held for sign-off wait. A sign-off on the dashboard pays within five seconds, with the handler and the time on the payment.
- [ ] No claim fails for want of a database connection (no step or failure reason names one). While the N=25 dispatch runs I sample `pg_stat_activity` through the Supabase MCP server for connections whose user is `postgres`, and the highest count is 12 or fewer.
- [ ] The first model calls have a non-zero cost in `model_calls`. If the cost is zero, I stop and fix how it is read before going on. The runs record `openai/gpt-6-luna` and `low`.
- [ ] An evaluation of the evaluation set at N=25 and one of the held-out set's five `tiny` claims at N=5 appear on the scoreboard with every measure, and the queue page's counts are the same before and after them.
- [ ] Through Langfuse's API (keys from `.env`, never printed), the claims of the N=25 dispatch are found together by its tag, one session for each claim.
- [ ] No claim from the live runs has more than one decision or one payment, and none is left `in_progress` that I did not stop on purpose or that is not waiting on its retries.
- [ ] I report what the structure review found, what each live run cost and how long it took, the scores of the two evaluations as they appear on the scoreboard, and any slowdown from the connection limit.
- [ ] `git status` is clean after the final commit, no commit used `--no-verify`, and nothing was pushed.

## After the plan is approved

Each phase is built with tests, every criterion is checked, the boxes above are ticked, `docs/STATUS.md` is updated and the phase is committed with the pre-commit hook passing. Only Phase 6 uses Supabase, Langfuse and the real model, and only for the runs listed there. I create no AWS resources, and on Supabase I only touch the `undercover` schema. When Phase 6 is done I run `npm run check` and report the results.
