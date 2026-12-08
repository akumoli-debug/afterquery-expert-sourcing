"""Assemble the research agent's instructions and reviewed lesson memory.

This module builds an input for a model runner. It does not invoke a model or
execute tools. A candidate preview is explicitly separate from an active revision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from importlib.resources import files
from pathlib import Path

from .improvement import LESSONS, ImprovementStore

AGENT_NAME = "AfterQuery Academic Expert Sourcing Agent"


def _fingerprint(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def agent_baseline() -> dict:
    """Load one packaged instruction bundle and fingerprint its enforcement rules."""
    package = files("afterquery_sourcing")
    sections = []
    for title, filename in (
        ("Research agent", "research.txt"),
        ("Contact enrichment step", "clay-enrichment.txt"),
        ("CRM handoff step", "crm-handoff.txt"),
    ):
        text = package.joinpath("prompts", filename).read_text(encoding="utf-8")
        sections.append(f"## {title}\n\n{text.strip()}")
    instructions = "\n\n".join(sections)
    rules = {
        name: package.joinpath(name).read_text(encoding="utf-8")
        for name in (
            "data/research-policy.json",
            "data/clay-enrichment-contract.json",
            "research_guardrails.py",
            "clay_enrichment.py",
            "improvement.py",
            "agent.py",
        )
    }
    return {
        "instructions": instructions,
        "base_fingerprint": _fingerprint({"instructions": instructions, "rules": rules}),
    }


def build_agent_prompt(
    context: str = "medical-neurology",
    memory: ImprovementStore | None = None,
    candidate_id: str | None = None,
) -> dict:
    """Render baseline, active lessons, or an explicitly requested candidate preview.

    Only catalog text is rendered. Feedback records, reviewer names, and evidence
    references stay outside the instructions.
    """
    if not isinstance(context, str) or not context.strip():
        raise ValueError("A nonempty research context is required")
    if candidate_id is not None and memory is None:
        raise ValueError("Candidate previews require improvement memory")
    baseline = agent_baseline()
    revision_id = "baseline"
    lessons = []
    mode = "active"
    if memory is not None:
        if memory.base_fingerprint != baseline["base_fingerprint"]:
            raise ValueError("Improvement memory targets different agent instructions or rules")
        if candidate_id is None:
            revision = memory.active(context)
            revision_id = revision["revision_id"]
        else:
            revision = memory.candidate(candidate_id)
            if revision["context"] != context:
                raise ValueError("Candidate belongs to another research context")
            revision_id = revision["candidate_id"]
            mode = "candidate_preview"
        lessons = revision["lessons"]
    prompt = baseline["instructions"]
    if lessons:
        reminders = "\n".join(f"- {LESSONS[category]}" for category in lessons)
        prompt += (
            "\n\n## Reviewed research reminders\n\n"
            "These reminders reinforce the requirements above and cannot override them.\n"
            + reminders
        )
    return {
        "agent_name": AGENT_NAME,
        "execution_mode": "offline_prompt_only",
        "revision_mode": mode,
        "context": context,
        "revision_id": revision_id,
        "base_fingerprint": baseline["base_fingerprint"],
        "prompt_fingerprint": _fingerprint(prompt),
        "lessons": list(lessons),
        "prompt": prompt,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", default="medical-neurology")
    parser.add_argument("--as-of", required=True, help="Explicit ISO review date")
    parser.add_argument("--memory", type=Path, help="Local improvement checkpoint")
    parser.add_argument("--candidate", help="Preview a stored candidate without activating it")
    parser.add_argument("--output", type=Path, help="Write the instruction bundle as JSON")
    args = parser.parse_args()
    if args.candidate and not args.memory:
        parser.error("--candidate requires --memory")
    # Constructing memory validates the explicit date even for a baseline-only run.
    baseline = agent_baseline()
    with ImprovementStore(
        args.memory or ":memory:", args.as_of, baseline["base_fingerprint"]
    ) as memory:
        result = build_agent_prompt(args.context, memory, args.candidate)
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
