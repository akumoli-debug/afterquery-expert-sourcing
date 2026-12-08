"""Offline examples only. All simulated people, sources and prices are fictional."""

import argparse
import json
import tempfile
from pathlib import Path

from .research_guardrails import Guardrails


def run(as_of):
    proof = {
        "source": "https://university.example/fictional-profile",
        "statement": "Synthetic fixture corroborates the identifier, author and source.",
        "validated_at": as_of,
        "source_kind": "institutional_profile",
        "claim_scope": "current",
    }
    identifier = {
        "namespace": "orcid",
        "value": "0000-0000-0000-001X",
        "verified": True,
        "source": "https://university.example/fictional-identifier-mapping",
    }
    # A checksum-valid ID is just a format fixture here, not a live verification.
    results = {
        "mode": "offline_simulation",
        "as_of": as_of,
        "live_calls": 0,
        "fixtures": "Synthetic names, assertions and prices; no real author identities are registered.",
    }
    policy = {"budgets": {"max_requests_per_run": 2, "max_cost_units_per_run": 2}}
    with tempfile.TemporaryDirectory() as temporary:
        database = Path(temporary) / "checkpoints.sqlite3"
        with Guardrails(database, as_of, policy) as gate:
            person = gate.resolve_identity("Synthetic Researcher", [identifier], proof)["expert_id"]
            for number in range(1, 4):
                gate.link_paper(
                    person,
                    [{"namespace": "doi", "value": "10.1234/demo." + str(number)}],
                    "published",
                    "in_scope",
                    proof,
                )
            duplicate = gate.link_paper(
                person,
                [{"namespace": "doi", "value": "https://doi.org/10.1234/DEMO.1"}],
                "published",
                "in_scope",
                proof,
            )
            results["duplicates"] = {
                "experts": gate.counts()["experts"],
                "paper_links": gate.counts()["links"],
                "repeat_link": duplicate["status"],
            }
            results["ambiguous_identity"] = gate.resolve_identity(
                "Synthetic Researcher", [], proof
            )["status"]
            results["missing_evidence"] = gate.link_paper(
                person,
                [{"namespace": "doi", "value": "10.1234/missing"}],
                "published",
                "in_scope",
                {},
            )["status"]
            gate.put_evidence(
                person, "current_affiliation", {"institution": "Synthetic University"}, proof
            )
            gate.start_run("demo-run")
            cached = gate.reserve_field_research(
                "demo-run", person, "current_affiliation", quoted_cost_units=1
            )
            results["cache_reuse"] = {
                "status": cached["status"],
                "requests_reserved": gate.counts()["requests"],
            }
            results["historical_affiliation"] = gate.put_evidence(
                person,
                "current_affiliation",
                {"institution": "Historical University"},
                proof
                | {
                    "source_kind": "publication",
                    "claim_scope": "historical",
                    "evidence_date": "2022-01-01",
                },
            )["status"]
            public = proof | {
                "source_kind": "public_profile",
                "statement": "Synthetic lab invites research partnerships.",
            }
            gate.put_evidence(
                person,
                "public_openness_signal",
                {"status": "explicit_offer", "offer_scope": "lab_or_organization"},
                public,
            )
            results["public_signal_to_interest"] = gate.put_evidence(
                person, "afterquery_interest", {"status": "interested"}, public
            )["status"]
            old_reply = proof | {
                "source_kind": "expert_reply",
                "organization": "AfterQuery",
                "subject_id": person,
                "evidence_date": "2026-10-01",
            }
            gate.put_evidence(
                person, "availability", {"status": "available", "hours_per_week": 5}, old_reply
            )
            results["old_availability"] = gate.get_evidence(person, "availability")["status"]
            results["unknown_pricing"] = gate.reserve_request("demo-run", "no-price", person)[
                "status"
            ]
            reservation = gate.reserve_request("demo-run", "fetch-1", person, quoted_cost_units=1)
            gate.finish_request(
                reservation["reservation_id"], "failed", {"reason": "Synthetic failure"}
            )
            reservation = gate.reserve_request("demo-run", "fetch-1", person, quoted_cost_units=1)
            gate.finish_request(reservation["reservation_id"], "completed", {"fixture": True})
        with Guardrails(database, as_of, policy) as gate:
            gate.start_run("demo-run")
            results["restart"] = {
                "completed_task": gate.reserve_request(
                    "demo-run", "fetch-1", person, quoted_cost_units=1
                )["status"],
                "new_task": gate.reserve_request(
                    "demo-run", "fetch-2", person, quoted_cost_units=1
                )["status"],
                "reserved_attempts": gate.counts()["requests"],
            }
            results["persistent_review_items"] = len(gate.review_items())
    results["limits"] = (
        "Offline checks demonstrate local rules. Source truth, model quality, live Clay enforcement and production throughput are untested."
    )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, help="ISO date for reproducible freshness checks")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(run(args.as_of), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
