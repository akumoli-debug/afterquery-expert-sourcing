"""Offline contract tests for the Clay enrichment and CRM handoff placeholders.

All enrichment, lookup and approval evidence is explicitly synthetic. These
tests make no service calls and never change the saved research contacts.
Run from the repository root: python3 -m unittest discover -s tests -v
"""

import json
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from afterquery_sourcing.clay_enrichment import (
    enrich_placeholder,
    prepare_request,
    propose_crm_handoff,
)

AS_OF = "2026-12-07"
EMAIL = "synthetic.researcher@university.example"
SOURCE = "https://university.example/people/synthetic-researcher"
PROTECTED_FIELDS = {
    "afterquery_interest",
    "availability",
    "recruiter_notes",
    "optout",
    "opt_out",
    "do_not_contact",
    "opt_out_or_suppression",
    "recruiter_owner",
    "outreach_history",
    "human_review_decision",
}


def days_ago(days):
    return (date.fromisoformat(AS_OF) - timedelta(days=days)).isoformat()


def orcid(number=1):
    """Return a checksum-valid identifier for a synthetic test fixture."""
    digits = str(number).zfill(15)
    total = 0
    for digit in digits:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    value = digits + ("X" if check == 10 else str(check))
    return "-".join(value[index : index + 4] for index in range(0, 16, 4))


def profile_fixture():
    return {
        "expert_id": "expert_fixture",
        "identity_status": "corroborated",
        "automation_gate": {"identity_resolution_status": "matched"},
        "candidate_name": "Synthetic Researcher",
        "author_identifiers": [
            {
                "namespace": "orcid",
                "value": orcid(),
                "verified": True,
                "source": SOURCE,
            }
        ],
        "current_affiliation": {
            "institution": "Synthetic University",
            "source_url": SOURCE,
            "checked_date": AS_OF,
        },
        "institution_domain": {
            "value": "university.example",
            "source_url": SOURCE,
            "checked_date": AS_OF,
        },
        "professional_contact": {"email": EMAIL, "source_url": SOURCE},
        "afterquery_interest": {"status": "unknown"},
        "availability": {"status": "unknown"},
    }


def proof(statement):
    return {"source": SOURCE, "statement": statement, "validated_at": AS_OF}


def set_path(mapping, path, value):
    target = mapping
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


class ClayPlaceholderTests(unittest.TestCase):
    def setUp(self):
        self.profile = profile_fixture()

    def response(self, profile=None):
        profile = self.profile if profile is None else profile
        prepared = prepare_request(profile, AS_OF)
        self.assertEqual(prepared["status"], "ready")
        request = prepared["request"]
        return {
            "mode": "mock",
            "status": "completed",
            "expert_id": request["expert_id"],
            "request_fingerprint": request["request_fingerprint"],
            "enriched_at": AS_OF,
            "person_match": {
                "status": "matched",
                "identifiers": [
                    {"namespace": item["namespace"], "value": item["value"]}
                    for item in profile["author_identifiers"]
                ],
                "evidence": proof("This identifier belongs to Synthetic Researcher."),
            },
            "work_email": {
                "email": EMAIL,
                "type": "professional",
                "origin": "published",
                "source": SOURCE,
                "ownership_evidence": {
                    **proof("The institutional profile publishes this expert's email."),
                    "email": EMAIL,
                    "expert_id": request["expert_id"],
                    "identifiers": deepcopy(request["author_identifiers"]),
                },
                "verification": {
                    "email": EMAIL,
                    "status": "valid",
                    "verified_at": AS_OF,
                    "provider": "synthetic_mock_verifier",
                    "source_reference": "mock:verification:fixture-one",
                },
            },
        }

    def completed(self, profile=None):
        profile = self.profile if profile is None else profile
        result = enrich_placeholder(profile, AS_OF, mock_response=self.response(profile))
        self.assertEqual(result["status"], "completed_mock")
        return result

    def review(self, enrichment):
        return {
            "mode": "mock",
            "approved": True,
            "result_fingerprint": enrichment["result_fingerprint"],
        }

    def lookup(self, record=None):
        request = prepare_request(self.profile, AS_OF)["request"]
        snapshot = {
            "mode": "mock",
            "expert_id": request["expert_id"],
            "request_fingerprint": request["request_fingerprint"],
            "checked_at": AS_OF,
        }
        if record is None:
            return {**snapshot, "status": "no_match", "records": []}
        return {**snapshot, "status": "matched", "records": [record]}

    def record(self):
        return {
            "mock_record_id": "mock_crm_fixture",
            "author_identifiers": [{"namespace": "orcid", "value": orcid()}],
            "identity_evidence": proof("The CRM record and expert share this identifier."),
            "afterquery_interest": {"status": "declined"},
            "availability": {"status": "unavailable"},
            "recruiter_notes": "Preserve the human's private note.",
            "optout": True,
        }

    def assert_placeholder(self, result):
        self.assertEqual(result["mode"], "placeholder_only")
        self.assertEqual(result["execution_status"], "not_executed")

    def assert_rejected(self, response):
        result = enrich_placeholder(self.profile, AS_OF, mock_response=response)
        self.assert_placeholder(result)
        self.assertEqual(result["status"], "review_needed")
        self.assertTrue(result["blockers"])
        self.assertFalse(result.get("result"))

    def assert_proposal(self, proposal, action):
        self.assert_placeholder(proposal)
        self.assertIsNone(proposal["remote_record_id"])
        self.assertEqual(proposal["proposed_action"], action)

    def test_request_requires_resolved_identity_and_is_deterministic(self):
        before = deepcopy(self.profile)
        first = prepare_request(self.profile, AS_OF)
        self.assertEqual(first["status"], "ready")
        self.assertEqual(first["request"]["expert_id"], "expert_fixture")
        self.assertTrue(first["request"]["request_fingerprint"])
        self.assertEqual(first, prepare_request(self.profile, AS_OF))
        self.assertEqual(self.profile, before)
        self.profile["automation_gate"]["identity_resolution_status"] = "created"
        self.assertEqual(prepare_request(self.profile, AS_OF)["status"], "ready")

    def test_unresolved_or_unverified_identity_cannot_prepare_request(self):
        variants = [
            (("expert_id",), None),
            (("identity_status",), "ambiguous"),
            (("automation_gate", "identity_resolution_status"), "identity_review_needed"),
            (("author_identifiers",), []),
            (("author_identifiers",), [None]),
            (
                ("author_identifiers",),
                [
                    {
                        "namespace": "orcid",
                        "value": orcid(),
                        "verified": False,
                        "source": SOURCE,
                    }
                ],
            ),
            (
                ("author_identifiers",),
                [
                    {
                        "namespace": "orcid",
                        "value": "0000-0000-0000-0000",
                        "verified": True,
                        "source": SOURCE,
                    }
                ],
            ),
        ]
        for path, value in variants:
            with self.subTest(path=path, value=value):
                profile = deepcopy(self.profile)
                set_path(profile, path, value)
                result = prepare_request(profile, AS_OF)
                self.assertEqual(result["status"], "identity_review_needed")
                self.assertFalse(result.get("request"))

    def test_missing_or_invalid_affiliation_inputs_block_request(self):
        variants = [
            (("candidate_name",), ""),
            (("current_affiliation",), {}),
            (("current_affiliation", "source_url"), None),
            (("current_affiliation", "checked_date"), "2020-01-01"),
            (("institution_domain",), {}),
            (("institution_domain", "source_url"), None),
            (("institution_domain", "checked_date"), "2026-12-08"),
        ]
        for path, value in variants:
            with self.subTest(path=path):
                profile = deepcopy(self.profile)
                set_path(profile, path, value)
                result = prepare_request(profile, AS_OF)
                self.assertEqual(result["status"], "input_review_needed")
                self.assertFalse(result.get("request"))

    def test_published_contact_without_mock_remains_unverified_and_not_run(self):
        before = deepcopy(self.profile)
        with patch("socket.socket", side_effect=AssertionError("No network allowed")):
            result = enrich_placeholder(self.profile, AS_OF)
        self.assert_placeholder(result)
        self.assertEqual(result["status"], "not_run")
        self.assertFalse(result["cache_hit"])
        self.assertFalse(result.get("result"))
        self.assertEqual(self.profile, before)
        response = self.response()
        response["work_email"].pop("verification")
        self.assert_rejected(response)

    def test_valid_published_or_provider_mock_has_explicit_nonexecuted_result(self):
        for origin in ("published", "provider_sourced"):
            with self.subTest(origin=origin):
                response = self.response()
                response["work_email"]["origin"] = origin
                response["availability"] = {"status": "available"}
                response["afterquery_interest"] = {"status": "interested"}
                before = deepcopy(response)
                result = enrich_placeholder(self.profile, AS_OF, mock_response=response)
                self.assert_placeholder(result)
                self.assertEqual(result["status"], "completed_mock")
                self.assertFalse(result["cache_hit"])
                self.assertTrue(result["result_fingerprint"])
                self.assertEqual(result["result"]["work_email"]["email"], EMAIL)
                self.assertTrue(PROTECTED_FIELDS.isdisjoint(result["result"]))
                self.assertEqual(response, before)

    def test_response_must_bind_to_exact_expert_request_and_all_identifiers(self):
        variants = [
            (("expert_id",), "different_expert"),
            (("request_fingerprint",), "different_request"),
            (("person_match", "status"), "ambiguous"),
            (("person_match", "identifiers"), []),
            (("person_match", "identifiers"), [{"namespace": "orcid", "value": orcid(2)}]),
            (
                ("person_match", "identifiers"),
                [
                    {"namespace": "orcid", "value": orcid()},
                    {"namespace": "orcid", "value": orcid(2)},
                ],
            ),
        ]
        for path, value in variants:
            with self.subTest(path=path, value=value):
                response = self.response()
                set_path(response, path, value)
                self.assert_rejected(response)
        self.profile["author_identifiers"].append(
            {
                "namespace": "openalex",
                "value": "A123456789",
                "verified": True,
                "source": SOURCE,
            }
        )
        incomplete = self.response()
        incomplete["person_match"]["identifiers"] = [{"namespace": "orcid", "value": orcid()}]
        self.assert_rejected(incomplete)

    def test_failure_no_match_and_ambiguity_are_not_success(self):
        for status, expected in (
            ("failed", "failed_mock"),
            ("no_match", "no_match_mock"),
            ("ambiguous", "review_needed"),
        ):
            with self.subTest(status=status):
                response = self.response()
                response["status"] = status
                result = enrich_placeholder(self.profile, AS_OF, mock_response=response)
                self.assert_placeholder(result)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result.get("result"))

    def test_live_or_unmarked_response_cannot_masquerade_as_mock(self):
        for mode in (None, "live", "placeholder_only"):
            with self.subTest(mode=mode):
                response = self.response()
                response["mode"] = mode
                self.assert_rejected(response)

    def test_guessed_personal_and_nonvalid_mailboxes_require_review(self):
        variants = [
            (("work_email", "origin"), "guessed"),
            (("work_email", "type"), "personal"),
            (("work_email", "email"), "not-an-email"),
        ] + [
            (("work_email", "verification", "status"), status)
            for status in ("catch_all", "role_based", "invalid", "unknown", None)
        ]
        for path, value in variants:
            with self.subTest(path=path, value=value):
                response = self.response()
                set_path(response, path, value)
                self.assert_rejected(response)
        role_address = self.response()
        for path in (
            ("work_email", "email"),
            ("work_email", "ownership_evidence", "email"),
            ("work_email", "verification", "email"),
        ):
            set_path(role_address, path, "info@university.example")
        self.assert_rejected(role_address)

    def test_ownership_and_verification_must_prove_the_same_email(self):
        variants = [
            (("work_email", "ownership_evidence"), {}),
            (("work_email", "ownership_evidence", "email"), "another@university.example"),
            (("work_email", "ownership_evidence", "statement"), ""),
            (("work_email", "ownership_evidence", "source"), None),
            (("work_email", "verification", "email"), "another@university.example"),
            (("work_email", "verification", "provider"), None),
            (("work_email", "verification", "source_reference"), None),
            (("person_match", "evidence"), {}),
        ]
        for path, value in variants:
            with self.subTest(path=path):
                response = self.response()
                set_path(response, path, value)
                self.assert_rejected(response)

    def test_every_result_date_is_fresh_and_thirty_day_boundary_is_stale(self):
        paths = [
            ("enriched_at",),
            ("person_match", "evidence", "validated_at"),
            ("work_email", "ownership_evidence", "validated_at"),
            ("work_email", "verification", "verified_at"),
        ]
        for path in paths:
            response = self.response()
            set_path(response, path, days_ago(29))
            with self.subTest(path=path, age=29):
                self.assertEqual(
                    enrich_placeholder(self.profile, AS_OF, mock_response=response)["status"],
                    "completed_mock",
                )
            for value in (days_ago(30), "2026-12-08", None, "not-a-date"):
                with self.subTest(path=path, value=value):
                    response = self.response()
                    set_path(response, path, value)
                    self.assert_rejected(response)

    def test_ownership_evidence_is_bound_to_the_exact_expert_and_all_identifiers(self):
        for key, value in (
            ("expert_id", None),
            ("expert_id", "different_expert"),
            ("identifiers", None),
            ("identifiers", []),
            ("identifiers", [{"namespace": "orcid", "value": orcid(2)}]),
        ):
            with self.subTest(key=key, value=value):
                response = self.response()
                response["work_email"]["ownership_evidence"][key] = value
                self.assert_rejected(response)
        self.profile["author_identifiers"].append(
            {
                "namespace": "openalex",
                "value": "A123456789",
                "verified": True,
                "source": SOURCE,
            }
        )
        incomplete = self.response()
        incomplete["work_email"]["ownership_evidence"]["identifiers"] = [
            {"namespace": "orcid", "value": orcid()},
        ]
        self.assert_rejected(incomplete)

    def test_explicit_expiry_on_result_ownership_or_verification_is_honored(self):
        paths = [
            ("valid_until",),
            ("work_email", "ownership_evidence", "valid_until"),
            ("work_email", "verification", "valid_until"),
        ]
        for path in paths:
            for expiry in (days_ago(1), AS_OF):
                with self.subTest(path=path, expiry=expiry):
                    response = self.response()
                    set_path(response, path, expiry)
                    self.assert_rejected(response)
            response = self.response()
            set_path(response, path, "2026-12-08")
            with self.subTest(path=path, expiry="2026-12-08"):
                result = enrich_placeholder(self.profile, AS_OF, mock_response=response)
                self.assertEqual(result["status"], "completed_mock")
                expired_cache = enrich_placeholder(self.profile, "2026-12-08", cached_result=result)
                self.assertEqual(expired_cache["status"], "not_run")
                self.assertFalse(expired_cache["cache_hit"])
                proposal = propose_crm_handoff(self.profile, result, "2026-12-08")
                self.assert_proposal(proposal, "enrichment_required")

    def test_exact_fresh_cache_reuses_result_without_mutating_inputs(self):
        completed = self.completed()
        before_profile, before_cache = deepcopy(self.profile), deepcopy(completed)
        cached = enrich_placeholder(self.profile, AS_OF, cached_result=completed)
        self.assert_placeholder(cached)
        self.assertEqual(cached["status"], "completed_mock")
        self.assertTrue(cached["cache_hit"])
        self.assertEqual(cached["result_fingerprint"], completed["result_fingerprint"])
        self.assertEqual(cached["result"], completed["result"])
        self.assertEqual(self.profile, before_profile)
        self.assertEqual(completed, before_cache)

    def test_changed_stale_or_tampered_cache_cannot_create_new_enrichment(self):
        cached = self.completed()
        changed = deepcopy(self.profile)
        changed["current_affiliation"]["institution"] = "Different Synthetic University"
        tampered = deepcopy(cached)
        tampered["result"]["work_email"]["email"] = "other@university.example"
        for profile, as_of, cache in (
            (changed, AS_OF, cached),
            (self.profile, "2027-01-06", cached),
            (self.profile, AS_OF, tampered),
        ):
            with self.subTest(
                as_of=as_of, changed=profile != self.profile, tampered=cache != cached
            ):
                result = enrich_placeholder(profile, as_of, cached_result=cache)
                self.assertEqual(result["status"], "not_run")
                self.assertFalse(result["cache_hit"])
                self.assertFalse(result.get("result"))
        renewed = enrich_placeholder(
            changed, AS_OF, mock_response=self.response(changed), cached_result=cached
        )
        self.assertEqual(renewed["status"], "completed_mock")
        self.assertFalse(renewed["cache_hit"])

    def test_handoff_requires_current_valid_enrichment(self):
        completed = self.completed()
        for enrichment, as_of in (
            (enrich_placeholder(self.profile, AS_OF), AS_OF),
            (completed, "2027-01-06"),
            ({"status": "completed_mock", "result_fingerprint": "fabricated"}, AS_OF),
        ):
            with self.subTest(as_of=as_of, enrichment=enrichment.get("status")):
                proposal = propose_crm_handoff(
                    self.profile,
                    enrichment,
                    as_of,
                    mock_lookup=self.lookup(),
                    human_review=self.review(completed),
                )
                self.assert_proposal(proposal, "enrichment_required")

    def test_lookup_is_required_and_ambiguous_or_contradictory_records_block(self):
        completed = self.completed()
        self.assert_proposal(propose_crm_handoff(self.profile, completed, AS_OF), "lookup_required")
        self.assert_proposal(
            propose_crm_handoff(
                self.profile,
                completed,
                AS_OF,
                mock_lookup={"mode": "live", "status": "no_match", "records": []},
                human_review=self.review(completed),
            ),
            "lookup_required",
        )
        conflict = self.record()
        conflict["author_identifiers"].append({"namespace": "orcid", "value": orcid(2)})
        stale = self.record()
        stale["identity_evidence"]["validated_at"] = days_ago(30)
        for lookup in (
            {**self.lookup(), "status": "ambiguous", "records": [self.record(), self.record()]},
            {**self.lookup(), "status": "matched", "records": [self.record(), self.record()]},
            self.lookup(conflict),
            self.lookup(stale),
        ):
            with self.subTest(lookup=lookup):
                proposal = propose_crm_handoff(
                    self.profile,
                    completed,
                    AS_OF,
                    mock_lookup=lookup,
                    human_review=self.review(completed),
                )
                self.assert_proposal(proposal, "identity_review_needed")
        self.profile["author_identifiers"].append(
            {
                "namespace": "openalex",
                "value": "A123456789",
                "verified": True,
                "source": SOURCE,
            }
        )
        completed = self.completed()
        incomplete_match = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(self.record()),
            human_review=self.review(completed),
        )
        self.assert_proposal(incomplete_match, "identity_review_needed")

    def test_contradictory_subject_bindings_in_person_or_crm_proof_block(self):
        for key, value in (
            ("expert_id", "different_expert"),
            ("identifiers", [{"namespace": "orcid", "value": orcid(2)}]),
        ):
            with self.subTest(proof="person", key=key):
                response = self.response()
                response["person_match"]["evidence"][key] = value
                self.assert_rejected(response)
            with self.subTest(proof="crm", key=key):
                completed = self.completed()
                record = self.record()
                record["identity_evidence"][key] = value
                proposal = propose_crm_handoff(
                    self.profile,
                    completed,
                    AS_OF,
                    mock_lookup=self.lookup(record),
                    human_review=self.review(completed),
                )
                self.assert_proposal(proposal, "identity_review_needed")

    def test_lookup_snapshot_must_bind_to_current_subject_request_and_day(self):
        completed = self.completed()
        for record in (None, self.record()):
            for key, value in (
                ("expert_id", "different_expert"),
                ("request_fingerprint", "different_request"),
                ("checked_at", days_ago(1)),
                ("checked_at", None),
            ):
                with self.subTest(matched=record is not None, key=key, value=value):
                    lookup = self.lookup(record)
                    lookup[key] = value
                    proposal = propose_crm_handoff(
                        self.profile,
                        completed,
                        AS_OF,
                        mock_lookup=lookup,
                        human_review=self.review(completed),
                    )
                    self.assert_placeholder(proposal)
                    self.assertIsNone(proposal["remote_record_id"])
                    self.assertIn(
                        proposal["proposed_action"], {"lookup_required", "identity_review_needed"}
                    )
                    self.assertFalse(proposal.get("proposed_field_changes"))

    def test_human_approval_must_be_explicit_mock_and_bound_to_result(self):
        completed = self.completed()
        for review in (
            None,
            {**self.review(completed), "approved": False},
            {**self.review(completed), "mode": "live"},
            {**self.review(completed), "result_fingerprint": "another_result"},
        ):
            with self.subTest(review=review):
                proposal = propose_crm_handoff(
                    self.profile,
                    completed,
                    AS_OF,
                    mock_lookup=self.lookup(),
                    human_review=review,
                )
                self.assert_proposal(proposal, "human_review_required")

    def test_insert_proposal_is_idempotent_and_cannot_infer_protected_fields(self):
        completed = self.completed()
        lookup, review = self.lookup(), self.review(completed)
        before = deepcopy((self.profile, completed, lookup, review))
        first = propose_crm_handoff(
            self.profile, completed, AS_OF, mock_lookup=lookup, human_review=review
        )
        second = propose_crm_handoff(
            self.profile, completed, AS_OF, mock_lookup=lookup, human_review=review
        )
        self.assert_proposal(first, "insert")
        self.assertTrue(first["proposal_key"])
        self.assertEqual(first["proposal_key"], second["proposal_key"])
        self.assertTrue(first["proposed_field_changes"])
        self.assertTrue(PROTECTED_FIELDS.isdisjoint(first["proposed_field_changes"]))
        self.assertEqual((self.profile, completed, lookup, review), before)

    def test_update_preserves_protected_fields_and_conflicting_email(self):
        completed = self.completed()
        record = self.record()
        lookup = self.lookup(record)
        before = deepcopy(lookup)
        update = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=lookup,
            human_review=self.review(completed),
        )
        self.assert_proposal(update, "update")
        self.assertTrue(PROTECTED_FIELDS.isdisjoint(update["proposed_field_changes"]))
        self.assertEqual(lookup, before)
        record["professional_contact"] = {
            "email": "existing@university.example",
            "source_url": SOURCE,
        }
        proposal = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(record),
            human_review=self.review(completed),
        )
        self.assert_proposal(proposal, "contact_review_needed")
        self.assertFalse(proposal.get("proposed_field_changes"))
        self.assertEqual(record["professional_contact"]["email"], "existing@university.example")

    def test_existing_identical_fields_produce_unchanged_proposal(self):
        completed = self.completed()
        record = self.record()
        first = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(record),
            human_review=self.review(completed),
        )
        self.assert_proposal(first, "update")
        for field, change in first["proposed_field_changes"].items():
            record[field] = deepcopy(
                change["proposed_value"]
                if isinstance(change, dict) and "proposed_value" in change
                else change["after"]
                if isinstance(change, dict) and "after" in change
                else change
            )
        second = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(record),
            human_review=self.review(completed),
        )
        self.assert_proposal(second, "unchanged")
        self.assertFalse(second["proposed_field_changes"])

    def test_matched_lookup_requires_a_structured_record(self):
        completed = self.completed()
        for value in (None, [], False, "record", 0):
            with self.subTest(record=value):
                lookup = {**self.lookup(), "status": "matched", "records": [value]}
                proposal = propose_crm_handoff(
                    self.profile,
                    completed,
                    AS_OF,
                    mock_lookup=lookup,
                    human_review=self.review(completed),
                )
                self.assert_proposal(proposal, "identity_review_needed")
                self.assertFalse(proposal["proposed_field_changes"])

    def test_malformed_json_status_and_source_fields_return_blockers(self):
        for value in ([], {}, False, 1):
            with self.subTest(kind="identity_status", value=value):
                profile = deepcopy(self.profile)
                profile["automation_gate"]["identity_resolution_status"] = value
                self.assertEqual(
                    prepare_request(profile, AS_OF)["status"], "identity_review_needed"
                )
            for path in (("status",), ("work_email", "origin"), ("work_email", "source")):
                with self.subTest(kind="response", path=path, value=value):
                    response = self.response()
                    set_path(response, path, value)
                    self.assert_rejected(response)
            with self.subTest(kind="known_source", value=value):
                profile = deepcopy(self.profile)
                profile["professional_contact"]["source_url"] = value
                self.assertEqual(prepare_request(profile, AS_OF)["status"], "input_review_needed")

    def test_nonfinite_mock_values_fail_closed_at_response_cache_and_lookup(self):
        response = self.response()
        response["work_email"]["extra"] = float("nan")
        self.assert_rejected(response)
        completed = self.completed()
        cache = deepcopy(completed)
        cache["result"]["extra"] = float("nan")
        self.assertEqual(
            enrich_placeholder(self.profile, AS_OF, cached_result=cache)["status"], "not_run"
        )
        self.assert_proposal(propose_crm_handoff(self.profile, cache, AS_OF), "enrichment_required")
        lookup = self.lookup()
        lookup["extra"] = float("nan")
        self.assert_proposal(
            propose_crm_handoff(
                self.profile,
                completed,
                AS_OF,
                mock_lookup=lookup,
                human_review=self.review(completed),
            ),
            "lookup_required",
        )

    def test_existing_verification_requires_well_formed_exact_email_evidence(self):
        completed = self.completed()
        verification = completed["result"]["work_email"]["verification"]
        variants = [None, [], {}, "valid"] + [
            {**verification, key: value}
            for key, value in (
                ("email", "another@university.example"),
                ("email", None),
                ("provider", None),
                ("source_reference", {}),
                ("verified_at", "2026-12-08"),
                ("verified_at", None),
                ("valid_until", []),
            )
        ]
        for value in variants:
            with self.subTest(verification=value):
                record = self.record()
                record["professional_contact"] = {"email": EMAIL, "verification": value}
                proposal = propose_crm_handoff(
                    self.profile,
                    completed,
                    AS_OF,
                    mock_lookup=self.lookup(record),
                    human_review=self.review(completed),
                )
                self.assert_proposal(proposal, "contact_review_needed")
                self.assertFalse(proposal["proposed_field_changes"])

    def test_older_or_same_day_valid_result_cannot_replace_conflicting_verification(self):
        for new_date in (days_ago(1), AS_OF):
            for old_status in ("invalid", "catch_all", "unknown"):
                with self.subTest(new_date=new_date, old_status=old_status):
                    response = self.response()
                    response["enriched_at"] = new_date
                    response["work_email"]["verification"]["verified_at"] = new_date
                    completed = enrich_placeholder(self.profile, AS_OF, mock_response=response)
                    record = self.record()
                    record["professional_contact"] = {
                        "email": EMAIL,
                        "verification": {
                            **self.response()["work_email"]["verification"],
                            "status": old_status,
                        },
                    }
                    proposal = propose_crm_handoff(
                        self.profile,
                        completed,
                        AS_OF,
                        mock_lookup=self.lookup(record),
                        human_review=self.review(completed),
                    )
                    self.assert_proposal(proposal, "contact_review_needed")
                    self.assertFalse(proposal["proposed_field_changes"])

    def test_expired_verification_is_replaced_without_losing_contact_annotations(self):
        completed = self.completed()
        record = self.record()
        record["research_review_status"] = "reviewed_by_recruiter"
        record["professional_contact"] = {
            "email": EMAIL,
            "human_note": "Use this person's preferred title.",
            "other_contacts": [{"kind": "public_profile", "url": SOURCE}],
            "verification": {
                **completed["result"]["work_email"]["verification"],
                "valid_until": AS_OF,
            },
        }
        before = deepcopy(record)
        proposal = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(record),
            human_review=self.review(completed),
        )
        self.assert_proposal(proposal, "update")
        contact = proposal["proposed_field_changes"]["professional_contact"]
        self.assertNotIn("valid_until", contact["verification"])
        self.assertEqual(contact["human_note"], record["professional_contact"]["human_note"])
        self.assertEqual(
            contact["other_contacts"], record["professional_contact"]["other_contacts"]
        )
        self.assertNotIn("research_review_status", proposal["proposed_field_changes"])
        self.assertEqual(record, before)

    def test_new_inserts_start_in_research_review(self):
        completed = self.completed()
        proposal = propose_crm_handoff(
            self.profile,
            completed,
            AS_OF,
            mock_lookup=self.lookup(),
            human_review=self.review(completed),
        )
        self.assert_proposal(proposal, "insert")
        self.assertEqual(
            proposal["proposed_field_changes"]["research_review_status"], "ready_for_human_review"
        )

    def test_maximum_iso_date_does_not_overflow_freshness_checks(self):
        profile = deepcopy(self.profile)
        for field in ("current_affiliation", "institution_domain"):
            profile[field]["checked_date"] = "9999-12-31"
        self.assertEqual(prepare_request(profile, "9999-12-31")["status"], "ready")
        self.assertEqual(prepare_request(profile, AS_OF)["status"], "input_review_needed")

    def test_malformed_or_newer_existing_metadata_requires_review(self):
        completed = self.completed()
        for value in (
            [],
            "complete",
            {"status": "completed_mock"},
            {"status": "completed_mock", "enriched_at": "2026-12-08"},
        ):
            with self.subTest(metadata=value):
                record = self.record()
                record["clay_enrichment"] = value
                self.assert_proposal(
                    propose_crm_handoff(
                        self.profile,
                        completed,
                        AS_OF,
                        mock_lookup=self.lookup(record),
                        human_review=self.review(completed),
                    ),
                    "contact_review_needed",
                )

    def test_existing_contact_sources_and_ownership_cannot_hide_conflicts(self):
        completed = self.completed()
        ownership = completed["result"]["work_email"]["ownership_evidence"]
        variants = [{"source": []}, {"source_url": {}}] + [
            {"ownership_evidence": value}
            for value in (
                None,
                [],
                {},
                {**ownership, "expert_id": "different_expert"},
                {**ownership, "email": "different@university.example"},
                {**ownership, "validated_at": "2026-12-08"},
                {**ownership, "valid_until": []},
            )
        ]
        for fields in variants:
            with self.subTest(fields=fields):
                record = self.record()
                record["professional_contact"] = {"email": EMAIL, **fields}
                self.assert_proposal(
                    propose_crm_handoff(
                        self.profile,
                        completed,
                        AS_OF,
                        mock_lookup=self.lookup(record),
                        human_review=self.review(completed),
                    ),
                    "contact_review_needed",
                )

    def test_saved_research_contacts_remain_not_run_without_fabricated_verification(self):
        saved = json.loads(
            (Path(__file__).resolve().parents[1] / "examples/neurology-research.json").read_text(
                encoding="utf-8"
            )
        )
        candidates = [case["candidate"] for case in saved["cases"] if case.get("candidate")]
        self.assertEqual(len(candidates), 2)
        for candidate in candidates:
            with self.subTest(candidate=candidate["candidate_name"]):
                before = deepcopy(candidate)
                result = enrich_placeholder(candidate, AS_OF)
                self.assert_placeholder(result)
                self.assertEqual(result["status"], "not_run")
                self.assertFalse(result.get("result"))
                self.assertEqual(candidate, before)
                self.assertEqual(candidate["afterquery_interest"]["status"], "unknown")
                self.assertEqual(candidate["availability"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
