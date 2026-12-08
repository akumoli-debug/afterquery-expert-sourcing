# Initial offline review — 2026-12-07

These reports preserve the review of the original flat-layout prototype, as uploaded in commit [`fc414e0`](https://github.com/akumoli-debug/afterquery-expert-sourcing/commit/fc414e0f7224596a42276bbc57f33ce52d802a8c).

| File | Record |
| --- | --- |
| [`final-review.txt`](final-review.txt) | Human-readable findings and limitations |
| [`final-review.json`](final-review.json) | Test counts, reviewed-file hashes, fixes, and remaining work |
| [`guardrails-verification.json`](guardrails-verification.json) | Offline verification results |
| [`instruction-review-results.json`](instruction-review-results.json) | Review of four supplied synthetic instruction cases |

The original review recorded 90 passing automated tests. The instruction-case review was a separate assessment of supplied fixtures, not a deployed-model benchmark. No live enrichment, outreach, CRM write, Snowflake execution, or public-source refresh occurred during that audit.

Paths, commands, and SHA-256 hashes inside these reports refer to files under `academic-expert-sourcing/` at the original commit. They are historical evidence, not current-tree checksums. For example, the original report can be inspected with:

```sh
git show fc414e0:academic-expert-sourcing/final-review.json
```

The repository has since been reorganized into a Python package, tests, prompts, examples, and documentation. Use the current [development checks](../../../README.md#development-checks) to validate the working tree. Passing the historical audit does not establish that later changes pass those checks.
