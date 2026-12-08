# AfterQuery Academic Expert Sourcing Agent

An agent prototype that finds academic experts through medical neurology papers and prepares evidence-backed profiles for AfterQuery's recruiting team.

One research agent screens papers, investigates authors, checks public collaboration signals, and prepares a contact handoff. Its packaged instructions work with Python checks for identity, evidence freshness, request budgets, and contact enrichment. A local improvement memory can adapt those instructions using reviewed feedback.

The repository assembles agent instructions and runs offline checks; a model/tool runner is not connected. Clay and CRM steps accept synthetic responses only. MCP and Snowflake remain placeholders, and no outreach is sent.

## Quickstart

Requires Python 3.11 or newer. The runtime uses the Python standard library.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/afterquery-demo --as-of 2026-12-07
.venv/bin/afterquery-agent-prompt --as-of 2026-12-07 --output /tmp/afterquery-agent.json
.venv/bin/afterquery-improvement-demo --as-of 2026-12-07
```

The demo uses fictional records and a temporary SQLite database. Its explicit date keeps freshness checks reproducible. It prints a report and removes the database when finished.

`afterquery-agent-prompt` writes the agent's assembled instructions and revision metadata for use by a model runner. The improvement demo exercises the feedback and evaluation gates with fictional records; it deliberately leaves the baseline active.

## How the agent improves

The implemented form of self-improvement is **reviewed instruction adaptation**:

1. A reviewer records a specific correction against the research context and instruction revision that produced it.
2. Repeated corrections across multiple runs can propose a focused reminder from a fixed research lesson catalog.
3. A reviewer compares the baseline and candidate on separate held-out cases. Promotion requires an improvement, no case-level regression, and every critical check passing.
4. Approval of that exact evaluation activates the revision. Future instruction bundles for that context include its lessons. Previous revisions remain available for rollback.

The loop cannot rewrite code or relax evidence, availability, contact, budget, or connection rules. Synthetic results cannot activate a revision. Evaluation labels and reviewer identities are supplied by the operator; the code validates their consistency, not their truth. No real performance improvement has been demonstrated yet. See [the improvement contract](docs/improvement.md).

## Repository map

| Location | Contents |
| --- | --- |
| [`src/afterquery_sourcing/`](src/afterquery_sourcing/) | Agent instruction composer, improvement memory, research checkpoints, and mock enrichment |
| [`src/afterquery_sourcing/data/`](src/afterquery_sourcing/data/) | Default research policy and internal enrichment contract |
| [`tests/`](tests/) | Identity, evidence, budget, contact, and workflow regression tests |
| [`src/afterquery_sourcing/prompts/`](src/afterquery_sourcing/prompts/) | Canonical instructions for the single agent and its handoff steps |
| [`examples/`](examples/) | Public-source neurology sample, synthetic reports, CRM mapping, and illustrative Snowflake schema |
| [`docs/architecture.md`](docs/architecture.md) | Data flow, state transitions, and design decisions |
| [`docs/operations.md`](docs/operations.md) | Call order, evidence requirements, and recovery rules |
| [`docs/improvement.md`](docs/improvement.md) | Reviewed feedback, candidate evaluation, activation, and rollback |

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
