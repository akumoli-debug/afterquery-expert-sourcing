# AfterQuery expert sourcing

Offline research checkpoints for sourcing academic experts from medical neurology papers.

The project combines a research prompt with Python checks for identity, evidence freshness, request budgets, and contact handoff. Clay enrichment and CRM lookups accept synthetic responses only. All service connections remain disabled; the code does not run a research model, send outreach, or write to a CRM.

## Quickstart

Requires Python 3.11 or newer. The runtime uses the Python standard library.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/afterquery-demo --as-of 2026-12-07
```

The demo uses fictional records and a temporary SQLite database. Its explicit date keeps freshness checks reproducible. It prints a report and removes the database when finished.

## Repository map

| Location | Contents |
| --- | --- |
| [`src/afterquery_sourcing/`](src/afterquery_sourcing/) | Research checkpoints, mock enrichment validation, and demo entry point |
| [`src/afterquery_sourcing/data/`](src/afterquery_sourcing/data/) | Default research policy and internal enrichment contract |
| [`tests/`](tests/) | Identity, evidence, budget, contact, and workflow regression tests |
| [`prompts/`](prompts/) | Research instructions and enrichment/CRM handoff requirements |
| [`examples/`](examples/) | Public-source neurology sample, synthetic reports, CRM mapping, and illustrative Snowflake schema |
| [`docs/architecture.md`](docs/architecture.md) | Data flow, state transitions, and design decisions |
| [`docs/operations.md`](docs/operations.md) | Call order, evidence requirements, and recovery rules |

## Development checks

```sh
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m build
```

The tests use fixed dates, temporary databases, and synthetic provider responses. Integration tests prohibit socket creation. These checks cover local behavior; they do not measure research accuracy, provider quality, or production throughput.

## Current scope

The [neurology research sample](examples/neurology-research.json) contains public-source profiles for human review. Identity/version/domain checks remain pending, Clay enrichment has not run, and AfterQuery interest and availability remain unknown. Public consulting activity is recorded separately from a person's confirmed willingness or capacity to work.

The enrichment contract is an internal mock interface, not a native Clay workflow import. The Snowflake schema is an unexecuted example. Live adapters and shared production state are outside this prototype.

## Historical material

The [original offline review](docs/reviews/2026-12-07/) records the initial implementation and its checks. Its paths and file hashes refer to that snapshot. The earlier outbound concept remains under [`retired/`](retired/) and is not part of the active workflow.
