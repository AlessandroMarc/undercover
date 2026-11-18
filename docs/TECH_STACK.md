# Tech stack

- `backend/`: FastAPI and SQLite. It serves the policy wording and the claims manual a numbered section at a time, and keeps runs and their to-do lists. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: LangChain's `create_agent` on OpenRouter. A queue agent plans a run as a to-do list, chooses the order and hands each claim to a fresh claim agent through a `work_claim` tool, which retries and recovers; the queue agent cannot decide or pay. `run(claim_id, thread_id)` is the claim agent's entry point and `run_queue(limit, thread_id)` the queue agent's. The pieces are LangChain's own middleware (model retries and a model call limit) and our own tools, with no other agent framework. Both agents reach claims, runs, the policy wording, the claims manual and their instructions only through the backend's API. They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
