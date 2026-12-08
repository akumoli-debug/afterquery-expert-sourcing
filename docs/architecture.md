# Architecture

The AfterQuery Academic Expert Sourcing Agent is a single research agent with a packaged instruction bundle, deterministic evidence checks, and local improvement memory. It screens papers, researches authors, and prepares evidence-backed contact proposals. The Python package assembles its instructions and decides whether supplied records can advance, should be reused, or need review. A model runner and live network adapters are not connected.

```text
Paper and author research
        |
        v
Identity + publication + evidence checks
        |
        v
Prepared contact request
        |
        v
Synthetic Clay result validation
        |
        v
Synthetic CRM lookup + review of the exact result
        |
        v
Proposed field changes (never executed)
```

## Module responsibilities

`agent.py` composes the canonical research and handoff instructions with approved research reminders for one context. It emits the base fingerprint, revision ID, and final prompt fingerprint. An explicit candidate preview can be generated for evaluation without changing the active revision. This is instruction preparation, not model execution.

`improvement.py` stores reviewed corrections, candidate revisions, paired evaluations, and activation/rollback history in local SQLite tables. It selects narrow lessons from a fixed catalog and requires reviewed improvement before promotion. It neither invents evaluation labels nor trains model weights. [The improvement contract](improvement.md) defines the inputs and promotion gates.

`research_guardrails.py` owns a local SQLite checkpoint database. It stores expert identifiers, publication aliases, expert/publication/version links, evidence history, review items, runs, and request reservations. Callers supply an explicit `as_of` date and must inspect each operation's result before continuing.

`clay_enrichment.py` prepares contact requests and validates explicitly marked mock responses. Its functions return new dictionaries without changing the supplied profile or CRM record. The module has no transport, credential handling, or remote write function.

The JSON files in `src/afterquery_sourcing/data/` provide the research policy and enrichment contract. Research settings can be overridden when constructing `Guardrails`; the effective policy is copied and frozen for each run. The enrichment contract describes this project's interface, not Clay's API.

## Identity and publication invariants

- A person is identified by corroborated, namespace-qualified identifiers. Names and email addresses do not authorize merges.
- Conflicting identifiers route to review. Similar names can trigger review for an otherwise unlinked identity; this is conservative duplicate detection, not proof that two records describe the same person.
- A publication can have DOI and PMID aliases only when the supplied evidence supports that association.
- An expert/publication/version link is unique. The caller must supply scope, authorship support, and an explicit version. Missing versions are not replaced with an invented default.

These checks validate structure and consistency. An identifier marked `verified` or a source URL in a record is still an assertion from the research step; the module does not fetch or establish the truth of that source.

## Evidence and recruiting state

Evidence is stored by expert, field, research context, and evidence-policy version. `validated_at` records when the claim was checked; `evidence_date` records when the underlying activity or confirmation occurred. Reading cached evidence never changes either date.

Freshness depends on the field and any earlier explicit expiry. Current affiliation and contact information require current professional sources. Historical publication metadata can support research relevance without establishing a current affiliation.

Unknown values preserve existing evidence. Older claims cannot replace newer evidence, and conflicting claims on the same effective date require review. An expired value remains visible with a stale or reconfirmation status.

Public openness, AfterQuery interest, and availability are distinct fields. A lab's invitation remains a lab-level signal. AfterQuery interest and availability require attributable, dated confirmation for the same expert and organization; availability is not inferred from an application or a consulting disclosure. Declines and unavailability remain in stored values after expiry.

## Request reservations and recovery

The caller reserves capacity before each source or model operation. SQLite `BEGIN IMMEDIATE` transactions serialize reservation checks and inserts, so concurrent connections cannot each spend the same remaining capacity. Failed attempts consume capacity, and retries retain the task ID while creating another charged attempt.

| Result | Caller action |
| --- | --- |
| `reserved` | Perform one operation within the reserved upper-bound cost, then record its outcome. |
| `already_completed` | Reuse the stored result. |
| `in_progress` | Reconcile the unknown outcome; do not automatically replay the operation. |
| `cached` | Reuse the fresh field evidence without another research request. |
| `deferred` or `review_needed` | Stop that task and retain the reported reason. |

The run ID persists across restarts. Reopening an existing run with a different policy is rejected, preventing a restart from resetting its budget. A finished request cannot be rewritten with a different outcome or result.

Cost units are adapter-supplied upper bounds, not measured dollars or Clay credits. Unknown pricing is rejected when a cost cap is enabled. Stable `paper:` and `candidate:` work keys allow discovery attempts to consume budgets before a canonical expert exists.

## Enrichment and CRM proposals

`prepare_request` requires resolved identity, current source-supported affiliation, and an institutional domain. It fingerprints the request so a response for another expert or an obsolete input snapshot cannot be reused.

`enrich_placeholder` accepts only explicitly synthetic responses. It independently checks the returned person match, ownership of the exact email, allowed professional domain, and fresh verification of that same address. Missing, guessed, shared-role, catch-all, invalid, and ambiguous results do not pass. Explicit expiry can shorten the contract's freshness window.

| Enrichment result | Meaning |
| --- | --- |
| `not_run` | No mock response was supplied, or research inputs are blocked. |
| `completed_mock` | The supplied synthetic result passed the local contract. |
| `failed_mock` or `no_match_mock` | A correctly bound synthetic attempt reported failure or no match. |
| `review_needed` | The supplied response failed validation. |

`propose_crm_handoff` requires a current lookup bound to the same expert and request, including an explicit no-match result before proposing an insert. Human review must be marked as synthetic and cover the exact enrichment fingerprint. The resulting action is `insert`, `update`, `unchanged`, or a specific blocking/review status.

Existing recruiter ownership, notes, outreach history, suppression, decisions, interest, and availability are not writable through this step. New inserts enter research review. Different, newer, or conflicting contact evidence requires review; unrelated contact annotations survive a permitted update.

Every returned change set has `execution_status=not_executed` and no remote record ID. A passing mock response does not establish live enrichment, email deliverability, or consent to outreach.

## Boundaries and tradeoffs

SQLite keeps the prototype inspectable and permits restart and concurrency tests without running another service. It is local checkpoint state, not an expert warehouse or a distributed coordination system. The example Snowflake schema is separate and is never executed by these modules.

The runtime uses only the standard library. String statuses and JSON-shaped records keep the boundary explicit without introducing an agent framework. The cost is that callers must handle status results and supply genuine source corroboration consistently.

The improvement loop adapts research reminders, not model weights or core policy. The baseline fingerprint covers packaged prompts, policies, and the enforcement/composition code. Catalog changes, stale evaluations, or another active revision invalidate the corresponding promotion assumptions. Fixed lessons keep reviewer and source text out of executable instructions, but limit adaptation to the existing research requirements.

The test suite exercises local failure handling and repeat behavior. It does not establish source truth, model reliability, provider pricing, or scale. Those require real adapters and a representative end-to-end evaluation before deployment.
