# Operating the local checkpoints

The workflow uses one research agent and local validation code. Clay, MCP, CRM, and Snowflake connections remain disabled placeholders. The Python modules make no network calls, send no outreach, and do not execute the Snowflake example. SQLite stores local checkpoint state; it is not the production expert database.

Repository paths below refer to the project root. The research checks live in `src/afterquery_sourcing/research_guardrails.py`; the mock contact-enrichment step lives in `src/afterquery_sourcing/clay_enrichment.py`. See [the enrichment instructions](../src/afterquery_sourcing/prompts/clay-enrichment.txt) for its input and response contract.

## Identity and evidence rules

Corroborated source identifiers resolve to a stable expert ID. DOI/PMID aliases resolve to one publication only when supporting evidence establishes that they refer to the same work. The expert–paper–version relationship is unique, so retries do not add duplicate links.

Names and emails never authorize merges. Similar names with unlinked identifiers trigger review. Different name forms can still describe the same person; the local checks do not guarantee perfect entity resolution. Every supplied identifier must be structurally valid and supported. A conflict blocks a merge even when another identifier matches exactly.

Missing identity support, paper version, scope, or authorship evidence creates a persistent review item. Preserve the rejected proposal, source, and reason. Optional missing contact information does not invalidate expertise. A profile ready for human research review may still be ineligible for an automatic identity merge.

The code validates the structure and consistency of supplied evidence. Source corroboration remains the responsibility of the research step and human reviewer.

## Request budgets

Reserve capacity before every source or model request, including discovery, scope screening, identity checks, extra fetches, and retries. Before identity resolution, use stable, source-qualified `paper:...` or `candidate:...` work keys; these are not person IDs. Reuse fresh evidence for the same expert, field, and context across papers.

| Limit | Default |
| --- | --- |
| Requests per run | 100 |
| Requests per subject | 5 |
| Distinct resolved experts per run | 20 |
| Attempts per task | 2 |

The configurable cost-unit cap requires a known upper-bound price. Cost units are not measured dollars or Clay credits. An adapter must reject a request or reserve additional capacity before exceeding its quoted upper bound. Every reservation consumes capacity even if the request fails. When using count-based budgets alone, disable the cost cap deliberately; never represent an unknown price as zero.

## Evidence freshness

Defaults are configured in `src/afterquery_sourcing/data/research-policy.json`:

| Field | Default refresh interval |
| --- | --- |
| Current affiliation, contact, public openness | 90 days |
| AfterQuery interest | 30 days |
| Availability | 14 days |

A stated earlier expiry takes precedence. Current professional facts require a current professional source; a historical paper affiliation does not establish a current affiliation. Historical publication dates do not expire research relevance.

`validated_at` records when the source content was inspected for the specific claim. A cache read or successful HTTP response does not renew it. `evidence_date` records the publication, activity, or confirmation date when known. Direct confirmations age from their confirmation date, not a later webpage visit.

Preserve declined or unavailable values and all opt-outs. `needs_reconfirmation` does not authorize outreach.

## Call order

1. Open `Guardrails(local_checkpoint_path, as_of=explicit_ISO_date)` and call `start_run(stable_run_id)`. The run's budget limits are frozen. Reuse that run ID on resume; do not create a new run to evade a limit. A malformed checkpoint must fail rather than silently reset state.
2. Before initial research, call `reserve_request` with a source-qualified paper or candidate key. Proceed only on `reserved`. Each extra fetch or model call needs a reservation. A retry retains its task ID and consumes another attempt.
3. Screen medical-neurology scope, call `resolve_identity` with corroborated identifiers, and call `link_paper` with scope/authorship support and an explicit version. Send conflicts to review.
4. Before an expert-field lookup, call `reserve_field_research` and handle its status as described below. Do not make a new request on a cache hit or an unresolved prior attempt.
5. Store accepted evidence with `put_evidence`, then record the request outcome and completed result with `finish_request`. Failed requests still consume their reservations. `get_evidence` never renews dates. Use separate context keys for different expertise briefs or projects; change `policy_version` when evidence rules change.
6. Preserve existing recruiting state. AfterQuery interest requires an attributable AfterQuery-specific reply, application, or recruiter-confirmed note. Availability requires an explicit expert reply or recruiter-confirmed note; an application alone does not establish capacity. Lab invitations remain lab-level public signals. Unknowns cannot erase known facts. The helper does not send reconfirmation messages.
7. After identity checks pass, prepare the Clay contact request. Disabled connections stay `not_run`; do not reserve provider credits or invent a response. Validate an explicitly supplied mock result for exact identity, contact ownership, and fresh verification. A CRM proposal then requires a current, subject-bound mock lookup and human review of that exact result. Fixture validation is unbilled; future provider attempts must use the durable request-budget checks. Enrichment cannot change protected recruiting state.

| Reservation status | Caller action |
| --- | --- |
| `cached` | Reuse the field evidence. |
| `reserved` | Perform one bounded operation. |
| `in_progress` | Reconcile the unknown outcome; do not replay. |
| `already_completed` | Reuse the saved result. |
| `deferred` / `review_needed` | Stop that task and preserve the reason. |

## Field evidence contract

| Field | Required meaning |
| --- | --- |
| `source` | URL or supplied authorized source reference |
| `statement` | Factual support for this exact field |
| `validated_at` | ISO date when the source content was inspected |
| `evidence_date` | Publication, activity, or confirmation date; `null` if unstated |
| `source_kind` | Applicable source type: `institutional_profile`, `author_profile`, `publication`, `public_profile`, `expert_reply`, `expert_application`, or `recruiter_confirmed_note` |
| `claim_scope` | `current` for current affiliation/contact; historical facts are stored separately |
| `subject_id`, `organization` | Required for direct interest/availability confirmations; organization must be `AfterQuery` |

Value objects retain stated conditions and `valid_until`. An `explicit_offer` requires `offer_scope=individual` or `offer_scope=lab_or_organization`. Conditional interest requires the actual conditions.

## Local verification

From the repository root, with the development virtual environment active:

```sh
python3 -m pip install -e '.[dev]'
python3 -m unittest discover -s tests -v
afterquery-demo --as-of 2026-12-07 --output /tmp/afterquery-guardrails-demo.json
```

The tests and demo make no network calls. The demo uses synthetic records and a temporary SQLite database, which it removes on completion. Its report contains outcomes only. The real research profiles are in `examples/neurology-research.json`; tests do not assign verified identities or completed enrichment to them.

## Reviewed agent improvements

Use `afterquery-agent-prompt` to assemble the agent's canonical instructions and active lessons for a research context. Preserve the returned `base_fingerprint` and `revision_id` with each run. After review, record corrections through `ImprovementStore`; the agent's own confidence is not reviewer feedback. See [the improvement contract](improvement.md) for proposal, evaluation, approval, and rollback requirements.

The instruction composer does not run a model. Candidate previews remain inactive until the exact evaluated revision is approved. Synthetic examples cannot activate lessons; existing evidence and connection requirements remain in force.

## Deployment boundary

A future executor must apply equivalent checks before each external action and use shared durable state. Running this code locally does not enforce behavior in Clay, prove source truth, establish provider prices, or validate throughput at scale. Production storage and adapters need implementation and an end-to-end test before a larger run.
