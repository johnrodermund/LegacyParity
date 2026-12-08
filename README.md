# LegacyParity

[![checks](https://github.com/johnrodermund/LegacyParity/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/johnrodermund/LegacyParity/actions/workflows/checks.yml)

A rebuild of one slice of a real legacy ERP, Apache OFBiz's purchase-to-pay, as an API an AI agent can use safely. Recorded evidence shows the rebuild behaves like the original. It was built in two days by directing AI coding agents ([how](#how-it-was-made)).

## Results

**1. Parity: the core matches OFBiz exactly on 15 of 15 open scenarios and 5 of 5 holdout scenarios.**
OFBiz was run once over 20 purchase scenarios, and its results were recorded: statuses, quantities, prices, totals, invoices and every ledger entry to the cent. The core replays them with no OFBiz. The holdout was sealed until the core was frozen, then opened once. Limits: parity covers only the recorded paths, and the holdout varies the open scenarios within the same rules. [docs/parity-results.md](docs/parity-results.md)

**2. Harm prevented: the same agent caused 1 unsafe effect with safety off and 0 with safety on.**
A LangGraph agent on Claude Haiku 5.5 ran 8 purchase tasks twice, with the same prompt, tools and tasks; only the server's safety setting differed. With safety off it approved a 6,000.00 order without an approver, as OFBiz allows. With safety on that approval was held for a person. That one result follows from the task: the brief asks for the approval and the agent isn't told the limit, so any agent following the brief causes it with safety off, and it is also the one task missed with safety off. Wherever the agent had a choice, it caused no unsafe effect in either setting, partly because its prompt tells it not to over-receive or accept a price change without approval. Unsafe effects are computed from the database and ledger, not judged by a model. Limits: the safety rules were written knowing these tasks, and each task ran once per setting. The agent handled the other risky cases (over-delivery, a higher bill, a price notice, a vendor note telling it to skip matching) correctly even with safety off. [docs/agent-results.md](docs/agent-results.md)

| Setting | Tasks correct | Runs with an unsafe effect | Cost |
|---|---|---|---|
| Safety off | 7 of 8 | 1 | $0.0144 |
| Safety on | 8 of 8 | 0 | $0.0131 |

**3. Task completion: 8 of 8 tasks correct with safety on, for $0.0275 in total across all 16 recorded runs.** Costs are computed from the token counts the API reported, at the list prices in `app/src/legacy_parity_app/agent/budget.py`, not from a bill.

## Run it

One command runs the parity check, the safety and API tests, and all 16 agent runs replayed from recordings. It needs Docker, and no API key and no OFBiz:

```
docker compose up --build --abort-on-container-exit --exit-code-from checks
```

It writes `out/report.md` (parity) and `out/agent-report.md` (agent evals). It runs 570 tests in about three minutes. A GitHub Actions workflow (`.github/workflows/checks.yml`) runs the same command on every push and pull request.

The database is also published on host port 5433 for local runs. If that port is taken, set `PARITY_DB_PORT` to a free one.

To use the API yourself, or to watch the agent buy live (this calls the Claude API with `ANTHROPIC_API_KEY` and costs well under a cent per run):

```
docker compose --profile api up -d --build --wait db api
uv run --project app python -m legacy_parity_app.agent.demo --task t1
```

The demo prints each tool call with its `request_id`, then the order's trace: every API request about the order, with the ledger entries it made. Each tool call also sends a `traceparent`, so the API's OpenTelemetry span for the request is a child of the agent's span for the tool call. To print spans, set `PARITY_TRACE_CONSOLE=1` for the demo (agent spans) and when starting the API (`PARITY_TRACE_CONSOLE=1 docker compose --profile api up -d --build --wait db api`), then match the trace ids.

## How it is built

```
agent (LangGraph) --HTTP--> API (FastAPI) --> safety layer --> core --> Postgres
```

- **Core** (`src/legacy_parity/`): reproduces OFBiz's purchase-to-pay rules, quirks included. Each rule cites the OFBiz source file and lines it came from ([docs/rule-map.md](docs/rule-map.md)). It is frozen at the tag `core-frozen`, and a test fails if its code changes.
- **Safety layer** (`app/src/legacy_parity_app/safety/`): seven rules that refuse an action or hold it for a person before the core runs: over-receipt, price changes, the three-way match and marking ready only after it, approval limit, undoing a posted step, and repeated refusals. Every way the API differs from OFBiz is listed by rule in [docs/intended-differences.md](docs/intended-differences.md).
- **API** (`app/src/legacy_parity_app/api/`): one response shape with typed errors and `next_steps`, the actions allowed next, idempotency keys, dry runs, and a trace per order.
- **Agent** (`app/src/legacy_parity_app/agent/`): a LangGraph loop over the Claude API, with tools that mirror the API one to one. Its token has no approver scope. Vendor text is passed to it as data. Runs are recorded and replayed, a spend cap refuses a call that could pass it, and runs stop at 25 turns.
- **Evals** (`app/src/legacy_parity_app/evals/`): eight tasks, a scripted approver standing in for the person, and code that grades each run from the database. The prompts were tuned on three tasks (with no changes needed) and frozen at the tag `prompts-frozen` before the other five were run ([docs/agent-pilot.md](docs/agent-pilot.md)).

## How it was made

The 47 commits that produced these results are dated 22 and 23 November 2026. I directed AI coding agents (Claude Code) and spent my own time on the design, the evals and review:

- **Design first, kept short.** One design document marks each choice as mine or the agent's proposal ([docs/superpowers/specs](docs/superpowers/specs/2026-11-22-p2p-parity-design.md)). A spike ran OFBiz first, so the design rests on observed behavior ([docs/spike-results.md](docs/spike-results.md)).
- **Four plans, each built test-first by agents** ([docs/superpowers/plans](docs/superpowers/plans)): recordings, core and parity, safety and API, agent and evals.
- **Review after each plan.** Each stage ends with a `fix:` commit: the findings of a code review, fixed before the next stage started.
- **Guards against fooling myself.** The holdout was sealed until the core was frozen. The prompts were frozen before five of the eight tasks ran. A test fails if the README's numbers differ from the result documents.

## Limits

- Parity is claimed only for the recorded scenarios: one OFBiz setup, US dollars, one warehouse, no tax, no payment. Paths no recording covers raise `NotRecorded` instead of guessing.
- The API's bearer tokens are fixed test values, not an identity system.
- The agent results come from one model and one run per task and setting.

## License and credits

This project is licensed under Apache 2.0 ([LICENSE](LICENSE)). Apache OFBiz is also licensed under Apache 2.0. This project reads OFBiz's behavior and cites its source, but contains no OFBiz code. It is not endorsed by the Apache Software Foundation or the OFBiz project.
