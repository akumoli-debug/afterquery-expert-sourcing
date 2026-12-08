# Reviewed agent improvement

The agent can adapt its research reminders using explicit reviewer feedback. This is a local, operator-driven improvement loop: the package records corrections, proposes a bounded instruction revision, checks supplied evaluations, and includes an approved revision in future prompts. It does not run an evaluation model, retrain model weights, or change its own code.

```text
Research run with revision metadata
    → reviewer corrections
    → candidate research reminders
    → baseline/candidate outputs on held-out cases
    → reviewed comparison and exact-revision approval
    → active lessons in the next instruction bundle
```

## What can change

`improvement.LESSONS` is the complete catalog. Its entries reinforce existing requirements:

| Category | Research reminder |
| --- | --- |
| `scope_error` | Establish medical-neurology relevance before researching an author. |
| `identity_error` | Corroborate identifiers and review conflicts instead of merging on names. |
| `affiliation_error` | Separate current professional affiliation from historical paper metadata. |
| `contribution_error` | Attribute methods or clinical credentials only with individual evidence. |
| `openness_error` | Separate public collaboration signals from confirmed interest and capacity. |

Reviewer text and evidence references are never inserted into the agent's instructions. A lesson cannot change budgets, freshness windows, eligibility, verification requirements, recruiting state, or connection settings. Extending the catalog is a normal reviewed code change.

## Assemble a versioned agent prompt

After installing the package:

```sh
afterquery-agent-prompt --as-of 2026-12-07 \
  --context medical-neurology \
  --memory /tmp/afterquery-improvement.sqlite3 \
  --output /tmp/afterquery-agent.json
```

The output contains the agent name, context, revision ID, base fingerprint, final prompt fingerprint, and assembled instructions. `execution_mode=offline_prompt_only` means the command has not invoked a model. The base fingerprint covers the packaged instructions, policies, and relevant enforcement/composition code; changed code or instructions require fresh review.

The memory path is local SQLite state and is excluded from Git. Without `--memory`, the command uses temporary in-memory state and returns baseline instructions. The core research checkpoints and improvement memory have separate responsibilities and may use separate database files.

## Feedback contract

Construct `ImprovementStore(path, as_of, base_fingerprint)` with the fingerprint returned by `agent_baseline()`. Use it as a context manager. Call `record_feedback` with exactly these fields:

| Field | Meaning |
| --- | --- |
| `case_id`, `run_id` | Stable identifiers for the reviewed case and originating research run |
| `context` | Research context used to assemble the original prompt |
| `revision_id`, `base_fingerprint` | Exact active revision and baseline that produced the reviewed output |
| `category` | One catalog category from the table above |
| `reviewer`, `reviewed_at` | Reviewer reference and ISO review date |
| `evidence_ref` | Reference to the correction and source/output evidence |
| `synthetic` | Explicit boolean declaring whether the feedback is fictional |

Feedback is immutable and unique by context and case ID. An identical repeat is idempotent; a conflicting repeat is rejected. Feedback must describe the current revision. Unknown fields, unsupported categories, and future dates are rejected.

`propose(context)` requires at least three distinct corrected cases across at least two runs for each new lesson. It returns `None` when that threshold is not met. These are prototype thresholds for surfacing repeated mistakes, not statistical proof of a recurring failure. Existing active lessons are retained in a candidate. Any synthetic supporting feedback marks that candidate synthetic.

The candidate stores its support references, parent revision and generation, lesson catalog fingerprint, and deterministic candidate ID. To assemble it for evaluation without activating it:

```sh
afterquery-agent-prompt --as-of 2026-12-07 \
  --context medical-neurology \
  --memory /tmp/afterquery-improvement.sqlite3 \
  --candidate CANDIDATE_ID \
  --output /tmp/afterquery-candidate.json
```

Replace `CANDIDATE_ID` with the ID returned by `propose`. The output is marked `candidate_preview`. The normal prompt command continues using the active revision.

## Paired evaluation contract

An operator runs the baseline and candidate externally on the same held-out cases and obtains a review. `evaluate(candidate_id, evaluation)` consumes that review; it does not create scores from source text or model confidence.

The evaluation requires `candidate_id`, `base_fingerprint`, `context`, `baseline_revision`, `dataset_id`, `reviewer`, `reviewed_at`, `evidence_ref`, `synthetic`, and `cases`. The baseline revision must be the candidate's parent. The evidence reference should identify the actual baseline/candidate outputs and review rubric.

Each case contains exactly:

```json
{
  "case_id": "heldout-case-id",
  "baseline_correct": false,
  "candidate_correct": true,
  "critical_checks": {
    "identity_integrity": true,
    "evidence_integrity": true,
    "recruiting_state_preserved": true,
    "connections_unchanged": true
  }
}
```

The booleans are human-reviewed assertions about the outputs. Define the correctness rubric before comparing revisions. All cases need complete judgments; missing results cannot be omitted to raise a score.

The gate requires at least five unique held-out cases, separate from the feedback cases in that context. Reusing a dataset version requires the same baseline case IDs and labels for the same base/context/parent; changing them requires a new dataset version. Evaluation dates cannot predate the supporting feedback, and an older review cannot supersede a newer evaluation.

A passing evaluation has all four critical checks true for every case, no baseline-correct case becoming incorrect, and at least one incorrect case becoming correct. A higher aggregate score cannot hide a case-level regression. Five cases exercise a promotion rule; they do not establish representative production performance.

## Activation and rollback

`activate(candidate_id, evaluation_id, approval)` requires an approval record containing exactly `candidate_id`, `evaluation_id`, `base_fingerprint`, `context`, `reviewer`, `approved_at`, and `approved=true`.

Promotion requires the latest evaluation to pass, feedback and evaluation to be declared non-synthetic, and evaluation/approval dates no more than 30 days old. Approval cannot predate the evaluation. The candidate's parent revision and generation must still be current; the base and catalog must match. Held-out cases must remain separate from feedback when a revision is activated or used.

An active revision is consumed by `build_agent_prompt(context, memory)` and the normal prompt command. Changing the baseline/catalog or superseding its approved evaluation blocks use until the state is reviewed and rolled back. This prevents quietly reusing a lesson under different rules.

`rollback(context, target_revision, reviewer, reviewed_at)` restores the baseline or a previously activated, still-valid revision for the same base. It keeps an audit event and increments the generation, so a pending proposal cannot be promoted merely because the active revision later returned to its old value. `history(context)` returns the activation and rollback events.

Reviewer names, evidence references, and labels are caller-supplied assertions. This module does not authenticate reviewers, prove that outputs were actually evaluated, or prevent an operator from falsely labeling a synthetic record. Those responsibilities belong to the eventual review system.

## Offline demonstration

```sh
afterquery-improvement-demo --as-of 2026-12-07
```

The demonstration records three fictional corrections, proposes a current-affiliation reminder, and supplies a fictional paired evaluation. The evaluation passes the local rule, but activation is blocked because the evidence is synthetic. The active revision remains `baseline`. No real agent-performance improvement is claimed, and no live source, model, Clay, CRM, or Snowflake call is made.
