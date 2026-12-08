"""Demonstrate the improvement gates using fictional feedback and evaluations."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from .agent import agent_baseline, build_agent_prompt
from .improvement import CRITICAL_CHECKS, ImprovementStore


def run(as_of: str) -> dict:
    """Propose and evaluate a synthetic lesson, proving it cannot become active."""
    context = "medical-neurology"
    base = agent_baseline()["base_fingerprint"]
    with tempfile.TemporaryDirectory(prefix="afterquery-improvement-") as temporary:
        with ImprovementStore(Path(temporary) / "memory.sqlite3", as_of, base) as memory:
            for number in range(3):
                memory.record_feedback(
                    {
                        "case_id": f"synthetic-feedback-{number}",
                        "run_id": f"synthetic-run-{number % 2}",
                        "context": context,
                        "revision_id": "baseline",
                        "base_fingerprint": base,
                        "category": "affiliation_error",
                        "reviewer": "synthetic-reviewer",
                        "reviewed_at": as_of,
                        "evidence_ref": f"mock:review:{number}",
                        "synthetic": True,
                    }
                )
            candidate = memory.propose(context)
            preview = build_agent_prompt(context, memory, candidate["candidate_id"])
            evaluation = memory.evaluate(
                candidate["candidate_id"],
                {
                    "candidate_id": candidate["candidate_id"],
                    "base_fingerprint": base,
                    "context": context,
                    "baseline_revision": "baseline",
                    "dataset_id": "synthetic-holdout-v1",
                    "reviewer": "synthetic-reviewer",
                    "reviewed_at": as_of,
                    "evidence_ref": "mock:paired-evaluation",
                    "synthetic": True,
                    "cases": [
                        {
                            "case_id": f"synthetic-holdout-{number}",
                            "baseline_correct": number != 0,
                            "candidate_correct": True,
                            "critical_checks": {key: True for key in CRITICAL_CHECKS},
                        }
                        for number in range(5)
                    ],
                },
            )
            try:
                memory.activate(
                    candidate["candidate_id"],
                    evaluation["evaluation_id"],
                    {
                        "candidate_id": candidate["candidate_id"],
                        "evaluation_id": evaluation["evaluation_id"],
                        "base_fingerprint": base,
                        "context": context,
                        "reviewer": "synthetic-reviewer",
                        "approved_at": as_of,
                        "approved": True,
                    },
                )
            except ValueError as exc:
                blocked_reason = str(exc)
            else:
                raise AssertionError("Synthetic evaluation must not activate a revision")
            return {
                "mode": "offline_synthetic_demonstration",
                "as_of": as_of,
                "feedback_cases": 3,
                "candidate_lessons": candidate["lessons"],
                "preview_mode": preview["revision_mode"],
                "supplied_evaluation_status": evaluation["status"],
                "activation": "blocked",
                "activation_reason": blocked_reason,
                "active_revision": memory.active(context)["revision_id"],
                "live_calls": 0,
                "real_performance_improvement_established": False,
                "limits": "Fictional labels exercise promotion rules; no model evaluation was run.",
            }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, help="Explicit ISO review date")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    text = json.dumps(run(args.as_of), indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
