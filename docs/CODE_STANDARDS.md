# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.

## Structure

These rules are about how the code is organized. A passing test run does not show that they are met, so they are checked in review (`docs/PROCESS.md`).

7. **One module for each boundary.** Every call to another system, such as the backend's API, goes through one module that holds the base URL and every path. No other module contains a URL, an `httpx` client or a request. If a second module needs a call, it adds a function to that module.
8. **One way to do each thing.** Do not write a second helper, client or format for a job the code already does. When a new feature needs a job done a second time, change the first one so both use it.
9. **Modules have one responsibility, and depend on each other openly.** Name a module for what it holds. A module named `main` is an entry point and holds no logic. No module reaches into another's internals, as in `from pkg import main as core`, and no function is imported only to be called by name through another module's alias. Dependencies point one way.
10. **Name each value once.** A string that stands for something, such as a status, a document name or a limit, is a named constant defined in one place. The same mapping, such as a status's label and color, is defined once and used everywhere.
11. **Functions do one thing.** A function that needs a long comment or more than about 40 lines, or that nests more than three levels, is split. Pass state through parameters or a context object, not closures and module-level variables.

## Agent code

12. **Harness, tools and rules are separate.** The harness (`harness.py`) builds the model, the retries and limits and runs an agent, and knows nothing about claims. The tools (`tools.py`) are all in one module, and a tool reads its state from LangChain's runtime context (`context_schema`, `ToolRuntime`) and never from a closure. The business rules around the agents (`workflows.py`) are separate again. The claim agent is a graph (`graph.py`) whose nodes take the place of middleware, and the agent's service (`service.py`) is a fourth part, routes only, which calls `workflows`.
13. **An agent can touch only its own work.** A tool that acts on a claim gets the claim from the context, not from an argument the model supplies.
14. **Instructions state a goal, not a procedure.** An agent's instructions say what it is for, what it has, what a good result contains and the hard rules. They are not a numbered script of steps. If a sequence must always happen, put it in code.

## Backend and dashboard

15. **Backend:** one router module for each area (claims, runs, documents, reference records), and shared helpers in one place. No SQL for a status uses a literal that is also a type: use the named constant.
16. **Dashboard:** one module for the API client, one source for each label, color and icon, and components that take what they show as props, not logic written inline in the JSX.
