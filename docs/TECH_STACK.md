# Tech stack

- `backend/`: FastAPI and SQLite, with a router module for each area (claims, runs, documents, reference records). It serves the policy wording and the claims manual a numbered section at a time, and keeps runs and their to-do lists. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: LangChain's `create_agent` on OpenRouter, with no other agent framework. `api.py` holds every call to the backend and its base URL. `tools.py` holds all the tools of the claim agent and the queue agent, which read their state from `ToolRuntime` and the agent's `context_schema`. `harness.py` builds the model, the retries and call limits, and runs an agent. `workflows.py` holds the business rules: `run_claim`, `work_claim` (which recovers from failures) and `run_queue`. `work.py` is the command line. A queue agent plans a run as a to-do list and hands each claim to a fresh claim agent through its `work_claim` tool, and cannot decide or pay itself. Both agents get their instructions from the backend's API. The default model is `deepseek/deepseek-v4.1-flash` with low reasoning effort, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
