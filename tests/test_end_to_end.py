"""Offline integration of actual guardrails, enrichment and mock CRM handoff.

All source assertions, emails, provider results and approvals are synthetic.
Network creation is patched to fail; the local registry is a temporary SQLite DB.
"""

import json
import socket
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from afterquery_sourcing.clay_enrichment import (
    CONTRACT,
    enrich_placeholder,
    prepare_request,
    propose_crm_handoff,
)
from afterquery_sourcing.research_guardrails import Guardrails

AS_OF = "2026-12-07"
SOURCE = "https://university.example/researcher"
EMAIL = "researcher@university.example"
IDENTIFIER = {
    "namespace": "orcid",
    "value": "0000-0000-0000-001X",
    "verified": True,
    "source": SOURCE,
}
PROOF = {
    "source": SOURCE,
    "statement": "Synthetic source identifies this researcher, publication and current institution.",
    "validated_at": AS_OF,
    "source_kind": "institutional_profile",
    "claim_scope": "current",
}


def completed_response(request):
    return {
        "mode": "mock",
        "status": "completed",
        "expert_id": request["expert_id"],
        "request_fingerprint": request["request_fingerprint"],
        "enriched_at": AS_OF,
        "person_match": {
            "status": "matched",
            "identifiers": deepcopy(request["author_identifiers"]),
            "evidence": deepcopy(PROOF),
        },
        "work_email": {
            "email": EMAIL,
            "type": "professional",
            "origin": "published",
            "source": SOURCE,
            "ownership_evidence": PROOF
            | {
                "email": EMAIL,
                "expert_id": request["expert_id"],
                "identifiers": deepcopy(request["author_identifiers"]),
            },
            "verification": {
                "email": EMAIL,
                "status": "valid",
                "verified_at": AS_OF,
                "provider": "synthetic-provider",
                "source_reference": "mock:verification:1",
            },
        },
    }


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db_path = Path(temporary.name) / "state.sqlite3"
        network = patch.object(
            socket, "socket", side_effect=AssertionError("Network forbidden in offline test")
        )
        network.start()
        self.addCleanup(network.stop)

    def researched_profile(self, guardrails):
        identity = guardrails.resolve_identity(
            "Synthetic Researcher", [deepcopy(IDENTIFIER)], deepcopy(PROOF)
        )
        self.assertIn(identity["status"], {"created", "matched"})
        expert_id = identity["expert_id"]
        for number in range(1, 4):
            linked = guardrails.link_paper(
                expert_id,
                [{"namespace": "doi", "value": "10.1234/fixture." + str(number)}],
                "published",
                "in_scope",
                deepcopy(PROOF),
            )
            self.assertIn(linked["status"], {"linked", "unchanged"})
        affiliation = {"institution": "Synthetic University"}
        self.assertEqual(
            guardrails.put_evidence(expert_id, "current_affiliation", affiliation, deepcopy(PROOF))[
                "status"
            ],
            "stored",
        )
        return {
            "expert_id": expert_id,
            "candidate_name": "Synthetic Researcher",
            "identity_status": "corroborated",
            "automation_gate": {"identity_resolution_status": identity["status"]},
            "author_identifiers": [deepcopy(IDENTIFIER)],
            "current_affiliation": affiliation | {"source_url": SOURCE, "checked_date": AS_OF},
            "institution_domain": {
                "value": "university.example",
                "source_url": SOURCE,
                "checked_date": AS_OF,
            },
            "professional_contact": {"email": EMAIL, "source_url": SOURCE},
            "availability": {"status": "unknown"},
            "afterquery_interest": {"status": "unknown"},
        }

    def lookup(self, request, records=None):
        return {
            "mode": "mock",
            "expert_id": request["expert_id"],
            "request_fingerprint": request["request_fingerprint"],
            "checked_at": AS_OF,
            "status": "matched" if records else "no_match",
            "records": records or [],
        }

    def review(self, result):
        return {
            "mode": "mock",
            "approved": True,
            "result_fingerprint": result["result_fingerprint"],
        }

    def test_research_to_enrichment_to_crm_proposal_and_repeat(self):
        with Guardrails(self.db_path, AS_OF) as gate:
            profile = self.researched_profile(gate)
            before = deepcopy(profile)
            self.assertEqual(gate.counts()["experts"], 1)
            self.assertEqual(gate.counts()["links"], 3)
            prepared = prepare_request(profile, AS_OF)
            self.assertEqual(prepared["status"], "ready")
            request = prepared["request"]
            pending = enrich_placeholder(profile, AS_OF)
            self.assertEqual(
                propose_crm_handoff(profile, pending, AS_OF)["proposed_action"],
                "enrichment_required",
            )
            enriched = enrich_placeholder(profile, AS_OF, completed_response(request))
            self.assertEqual(enriched["status"], "completed_mock")
            self.assertEqual(
                propose_crm_handoff(profile, enriched, AS_OF)["proposed_action"], "lookup_required"
            )
            lookup = self.lookup(request)
            self.assertEqual(
                propose_crm_handoff(profile, enriched, AS_OF, lookup)["proposed_action"],
                "human_review_required",
            )
            proposal = propose_crm_handoff(profile, enriched, AS_OF, lookup, self.review(enriched))
            self.assertEqual(proposal["proposed_action"], "insert")
            self.assertEqual(
                proposal["proposed_field_changes"]["research_review_status"],
                "ready_for_human_review",
            )
            self.assertEqual(proposal["execution_status"], "not_executed")
            self.assertIsNone(proposal["remote_record_id"])
            self.assertEqual(profile, before)
            # Apply a proposal to a local mock object only, then ensure a repeat is
            # unchanged and all pre-existing human recruiting state is preserved.
            record = deepcopy(proposal["proposed_field_changes"])
            record.update(
                {
                    "mock_record_id": "mock:record:1",
                    "identity_evidence": deepcopy(PROOF),
                    "afterquery_interest": {"status": "declined"},
                    "availability": {"status": "unavailable"},
                    "opt_out_or_suppression": True,
                    "recruiter_notes": "Synthetic note: retain.",
                }
            )
            snapshot = deepcopy(record)
            repeat = propose_crm_handoff(
                profile, enriched, AS_OF, self.lookup(request, [record]), self.review(enriched)
            )
            self.assertEqual(repeat["proposed_action"], "unchanged")
            self.assertEqual(record, snapshot)

    def test_resume_reuses_budgeted_mock_result_without_research_replay(self):
        with Guardrails(self.db_path, AS_OF) as gate:
            profile = self.researched_profile(gate)
            request = prepare_request(profile, AS_OF)["request"]
            task = "clay:" + request["request_fingerprint"]
            gate.start_run("integration-run")
            reservation = gate.reserve_request(
                "integration-run", task, profile["expert_id"], quoted_cost_units=1
            )
            self.assertEqual(reservation["status"], "reserved")
            enriched = enrich_placeholder(profile, AS_OF, completed_response(request))
            gate.finish_request(reservation["reservation_id"], "completed", enriched)
        with Guardrails(self.db_path, AS_OF) as gate:
            gate.start_run("integration-run")
            saved = gate.reserve_request(
                "integration-run", task, profile["expert_id"], quoted_cost_units=1
            )
            self.assertEqual(saved["status"], "already_completed")
            restored = enrich_placeholder(profile, AS_OF, cached_result=saved["result"])
            self.assertTrue(restored["cache_hit"])
            self.assertEqual(restored["result_fingerprint"], enriched["result_fingerprint"])
            self.assertEqual(gate.counts()["requests"], 1)

    def test_connection_configuration_and_real_examples_stay_disabled(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        contract = CONTRACT
        mapping = json.loads((examples / "crm-field-map.json").read_text(encoding="utf-8"))
        self.assertEqual(contract["connection"], mapping["clay_connection"])
        self.assertIs(contract["connection"]["live_calls_enabled"], False)
        for key in ("workspace_id", "workflow_id", "endpoint", "credentials"):
            self.assertIsNone(contract["connection"][key])
        self.assertIs(mapping["mcp_connection"]["live_calls_enabled"], False)
        samples = json.loads((examples / "neurology-research.json").read_text(encoding="utf-8"))
        for case in samples["cases"]:
            profile = case.get("candidate")
            if profile:
                self.assertIsNone(case["paper_version"])
                self.assertEqual(profile["clay_enrichment"]["status"], "not_run")
                self.assertIsNone(profile["clay_enrichment"]["result"])
                self.assertEqual(profile["afterquery_interest"]["status"], "unknown")
                self.assertEqual(profile["availability"]["status"], "unknown")

    def test_future_checkpoint_evidence_is_not_reused_after_clock_rollback(self):
        with Guardrails(self.db_path, AS_OF) as gate:
            profile = self.researched_profile(gate)
        with Guardrails(self.db_path, "2026-12-06") as gate:
            cached = gate.get_evidence(profile["expert_id"], "current_affiliation")
            self.assertEqual(cached["status"], "stale")
            self.assertEqual(cached["reason"], "future_cached_evidence_date")
            gate.start_run("clock-review")
            decision = gate.reserve_field_research(
                "clock-review", profile["expert_id"], "current_affiliation", quoted_cost_units=1
            )
            self.assertEqual(decision["status"], "review_needed")
            self.assertEqual(gate.counts()["requests"], 0)


if __name__ == "__main__":
    unittest.main()
