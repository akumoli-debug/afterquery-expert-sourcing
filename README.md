# AfterQuery expert sourcing

Local prototype for finding academic experts through medical neurology papers, checking identity and supporting evidence, and preparing contacts for Clay enrichment and CRM review.

The current workflow is in [`academic-expert-sourcing/`](academic-expert-sourcing/). It uses one research-agent instruction set plus local Python checks. Clay, MCP, CRM, and Snowflake connections are disabled placeholders. This repository does not deploy an agent, enrich real contacts, send outreach, or write to a CRM.

## Workflow

Paper scope check → author identity and expertise research → public collaboration signals → identity and evidence checks → placeholder Clay contact enrichment → contact validation and human review → proposed CRM record.

Public consulting or collaboration signals are separate from confirmed interest in AfterQuery and current availability. Missing evidence remains unknown or goes to review. The local modules check structured evidence and do not independently establish that source claims are true.

## Files to start with

| File | Purpose |
| --- | --- |
| [`claygent-instructions.txt`](academic-expert-sourcing/claygent-instructions.txt) | Research-agent instructions |
| [`operations.txt`](academic-expert-sourcing/operations.txt) | Operating order, budgets, evidence, and refresh rules |
| [`research_guardrails.py`](academic-expert-sourcing/research_guardrails.py) | Local identity, deduplication, evidence, budget, and checkpoint checks |
| [`research-policy.json`](academic-expert-sourcing/research-policy.json) | Configurable limits and freshness rules |
| [`clay-enrichment-instructions.txt`](academic-expert-sourcing/clay-enrichment-instructions.txt) | Placeholder enrichment and CRM handoff requirements |
| [`clay-enrichment-contract.json`](academic-expert-sourcing/clay-enrichment-contract.json) | Internal mock adapter contract; not a native Clay import |
| [`clay_enrichment.py`](academic-expert-sourcing/clay_enrichment.py) | Mock-only enrichment validation and CRM proposals |
| [`crm-coordinator-instructions.txt`](academic-expert-sourcing/crm-coordinator-instructions.txt) | Record handoff rules |
| [`crm-field-map.json`](academic-expert-sourcing/crm-field-map.json) | Example field mappings and disabled connection placeholders |
| [`snowflake-example.sql`](academic-expert-sourcing/snowflake-example.sql) | Illustrative, unexecuted Snowflake schema |
| [`test-results.json`](academic-expert-sourcing/test-results.json) | Original small public-source research sample |
| [`final-review.txt`](academic-expert-sourcing/final-review.txt) | Final offline test and review summary |
| [`final-review.json`](academic-expert-sourcing/final-review.json) | Detailed review results and reviewed-file hashes |

## Run the offline checks

From the repository root, with Python 3 installed:

```sh
python3 -m unittest discover -s academic-expert-sourcing -q
```

The implementation and tests use Python's standard library. The reviewed suite contains 90 tests: 52 research checks, 34 enrichment/CRM checks, and 4 integration tests. The integration tests forbid network creation. Four additional synthetic instruction cases are recorded in `instruction-review-results.json`.

To run the synthetic guardrails demonstration without replacing a saved report:

```sh
python3 academic-expert-sourcing/run_guardrails_demo.py --as-of 2026-12-07 --output /tmp/afterquery-guardrails-demo.json
```

Saved demo reports use synthetic data. They are not evidence of live enrichment or CRM writes. The two real expert profiles in `test-results.json` remain pending identity/version/domain checks, with Clay enrichment not run and AfterQuery interest and availability unknown. Public professional contact evidence in that sample is not deliverability verification.

## Archived work

[`retired/afterquery-outbound-2026-12-07/`](retired/afterquery-outbound-2026-12-07/) preserves the earlier outbound prospecting concept as historical material. It is not the current workflow and is not used by the active tests.

## Current limits

This is a locally tested prototype, not a connected production system. Live adapters, shared production state, genuine source corroboration, and a representative end-to-end evaluation are still required before deployment. No additional product improvements have been implemented as part of packaging this repository.
