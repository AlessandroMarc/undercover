# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend, the agent's service and the dashboard, and `npm run seed` loads `data/` into the database again (Supabase's `undercover` schema when `DATABASE_URL` is set).

`npm run check` runs every check:

- Python: ruff (lint and format), pyright, and pytest with 80% coverage
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests

The checks need no `.env`: the tests never call a model, Supabase or Langfuse, and the end-to-end tests use their own backend on SQLite and a stand-in for the agent's service. Everything `npm run dev` starts must work on Windows too, so its scripts are `node`, `uv run` or `vite` commands with no shell syntax.

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Say how the code is organized: the modules the plan adds or changes, what each one is responsible for, and where each boundary lives (the backend's API, the model, the database). The structure rules in `docs/CODE_STANDARDS.md` apply to the plan, so a plan that would break one is changed before it is written.
- Give each phase a structure criterion as well as behavior criteria, for example that one module holds all the calls to the API, checked by a test or a search.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Review the structure. Read your own diff against `docs/CODE_STANDARDS.md` before you tick anything off: search for repeated strings and URLs, list what each module imports from the others, and look for a second way of doing something the code already does. A phase that adds a second user of a helper, a client or a format refactors it in that phase, and does not copy it.
4. Tick off its criteria in the plan and update `docs/STATUS.md`.
5. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, review the whole change as a reviewer would, module by module, against `docs/CODE_STANDARDS.md`, fix what you find, run `npm run check` and report the results, including what the structure review found.

## Rules

- Add tests with each change. Tests never call a model; use a stub model.
- Passing checks do not make code reviewable. Structure is a requirement: a change that works but breaks `docs/CODE_STANDARDS.md` is not finished.
- Where a structure rule can be a test, make it one. For example, a test fails if any agent module but `agent/api.py` contains a URL or an `httpx` call.
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files.
