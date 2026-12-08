"""Offline regression tests for the research coordinator's durable guardrails.

All names, institutions, identifiers, URLs, and records below are synthetic.
Run from the repository root: python3 -m unittest discover -s tests -v
"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from afterquery_sourcing.research_guardrails import Guardrails

AS_OF = "2026-12-07"


def orcid(number):
    """Make a checksum-valid, synthetic ORCID for deterministic fixtures."""
    digits = str(number).zfill(15)
    total = 0
    for digit in digits:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    value = digits + ("X" if check == 10 else str(check))
    return "-".join(value[index : index + 4] for index in range(0, 16, 4))


def identity_id(number=1, namespace="orcid"):
    return {
        "namespace": namespace,
        "value": (
            orcid(number)
            if namespace == "orcid"
            else "A" + str(number)
            if namespace == "openalex"
            else str(number)
        ),
        "verified": True,
        "source": "https://identity.example.org/verified-profile",
    }


def evidence(statement="Institutional profile identifies the named expert.", **extra):
    result = {
        "source": "https://university.example.org/people/profile",
        "statement": statement,
        "validated_at": AS_OF,
        "source_kind": "institutional_profile",
        "claim_scope": "current",
    }
    result.update(extra)
    return result


def direct_evidence(expert_id, **extra):
    result = evidence(
        "The identified expert directly confirmed this for AfterQuery.",
        source="https://crm.example.org/expert-confirmation/1",
        source_kind="expert_reply",
        organization="AfterQuery",
        subject_id=expert_id,
        evidence_date="2026-12-01",
    )
    result.update(extra)
    return result


class GuardrailTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = Path(self.temporary.name) / "research.sqlite3"

    def open_guardrails(self, as_of=AS_OF, policy=None):
        return Guardrails(str(self.database), as_of=as_of, policy=policy)

    def expert(self, guardrails, number=1, name="Synthetic Researcher", proof_date=AS_OF):
        result = guardrails.resolve_identity(
            name, [identity_id(number)], evidence(validated_at=proof_date)
        )
        self.assertIn(result["status"], {"created", "matched"})
        self.assertIsNotNone(result["expert_id"])
        return result["expert_id"]

    def reserve(self, guardrails, task="task-one", expert_id=None, run="run-one", cost=1):
        return guardrails.reserve_request(run, task, expert_id, quoted_cost_units=cost)


class IdentityTests(GuardrailTestCase):
    def test_structurally_invalid_identifier_proofs_are_queued(self):
        with self.open_guardrails() as guardrails:
            for changed in (
                {"namespace": []},
                {"namespace": {}},
                {"source": []},
                {"source": {}},
                {"source": True},
            ):
                with self.subTest(changed=changed):
                    result = guardrails.resolve_identity(
                        "Synthetic Researcher", [dict(identity_id(), **changed)], evidence()
                    )
                    self.assertEqual(result["status"], "identity_review_needed")
            self.assertEqual(guardrails.counts()["experts"], 0)

    def test_middle_initial_variant_with_disjoint_ids_requires_duplicate_review(self):
        with self.open_guardrails() as guardrails:
            original = guardrails.resolve_identity(
                "Alice M Smith", [identity_id(101, namespace="openalex")], evidence()
            )
            self.assertEqual(original["status"], "created")
            proposed = guardrails.resolve_identity(
                "Alice Smith", [identity_id(202, namespace="semantic_scholar")], evidence()
            )
            self.assertEqual(proposed["status"], "identity_review_needed")
            self.assertIsNone(proposed.get("expert_id"))
            again = guardrails.resolve_identity(
                "Alice M Smith", [identity_id(101, namespace="openalex")], evidence()
            )
            self.assertEqual(again["status"], "matched")
            self.assertEqual(again["expert_id"], original["expert_id"])
            self.assertEqual(guardrails.counts()["experts"], 1)
            self.assertTrue(guardrails.review_items())

    def test_verified_identity_is_reused_across_papers_and_affiliation_change(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            original = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Synthetic University One"},
                evidence(validated_at="2026-12-01"),
            )
            self.assertEqual(original["status"], "stored")
            for doi in ("10.1234/synthetic.1", "10.1234/synthetic.2"):
                result = guardrails.link_paper(
                    expert_id,
                    [{"namespace": "doi", "value": doi}],
                    "published",
                    "in_scope",
                    evidence("This expert authored this medical neurology study."),
                )
                self.assertEqual(result["status"], "linked")
            update = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Synthetic University Two"},
                evidence("The institutional directory records the new affiliation."),
            )
            self.assertEqual(update["status"], "stored")
            match = guardrails.resolve_identity(
                "Synthetic Researcher, new institution", [identity_id()], evidence()
            )
            self.assertEqual(match["status"], "matched")
            self.assertEqual(match["expert_id"], expert_id)

    def test_homonyms_with_distinct_verified_orcids_remain_distinct(self):
        with self.open_guardrails() as guardrails:
            first = self.expert(guardrails, 1, "Alex Example")
            second = self.expert(guardrails, 2, "Alex Example")
            self.assertNotEqual(first, second)

    def test_name_without_identifier_does_not_merge(self):
        with self.open_guardrails() as guardrails:
            self.expert(guardrails, name="Alex Example")
            result = guardrails.resolve_identity("Alex Example", [], evidence())
            self.assertEqual(result["status"], "identity_review_needed")
            self.assertIsNone(result.get("expert_id"))

    def test_unverified_invalid_and_unknown_identifiers_block_resolution(self):
        cases = [
            dict(identity_id(), verified=False),
            dict(identity_id(), value="0000-0000-0000-0000"),
            dict(identity_id(), namespace="unknown-provider"),
        ]
        with self.open_guardrails() as guardrails:
            self.expert(guardrails)
            for bad_identifier in cases:
                with self.subTest(identifier=bad_identifier):
                    result = guardrails.resolve_identity(
                        "Synthetic Researcher", [identity_id(), bad_identifier], evidence()
                    )
                    self.assertEqual(result["status"], "identity_review_needed")
                    self.assertIsNone(result.get("expert_id"))

    def test_known_identifier_with_incompatible_new_orcid_requires_review(self):
        with self.open_guardrails() as guardrails:
            original = self.expert(guardrails)
            conflict = guardrails.resolve_identity(
                "Synthetic Researcher", [identity_id(1), identity_id(2)], evidence()
            )
            self.assertEqual(conflict["status"], "identity_review_needed")
            self.assertIsNone(conflict.get("expert_id"))
            self.assertEqual(self.expert(guardrails), original)
            self.assertNotEqual(self.expert(guardrails, 2), original)

    def test_identifiers_resolving_to_two_experts_cannot_merge(self):
        with self.open_guardrails() as guardrails:
            first = self.expert(guardrails, 1)
            second = self.expert(guardrails, 2)
            alias = identity_id(200, namespace="semantic_scholar")
            added_alias = guardrails.resolve_identity(
                "Synthetic Researcher", [identity_id(2), alias], evidence()
            )
            self.assertEqual(added_alias["expert_id"], second)
            result = guardrails.resolve_identity(
                "Synthetic Researcher", [identity_id(1), alias], evidence()
            )
            self.assertEqual(result["status"], "identity_review_needed")
            self.assertIsNone(result.get("expert_id"))
            self.assertEqual(self.expert(guardrails, 1), first)
            self.assertEqual(self.expert(guardrails, 2), second)
            self.assertTrue(guardrails.review_items())

    def test_identity_without_specific_corroboration_is_not_created(self):
        with self.open_guardrails() as guardrails:
            result = guardrails.resolve_identity("Alex Example", [identity_id()], {})
            self.assertEqual(result["status"], "identity_review_needed")

    def test_malformed_identifier_entries_are_queued_without_crashing(self):
        with self.open_guardrails() as guardrails:
            for identifiers in ([None], ["text"]):
                with self.subTest(identifiers=identifiers):
                    result = guardrails.resolve_identity("Alex Example", identifiers, evidence())
                    self.assertEqual(result["status"], "identity_review_needed")
                    self.assertIsNone(result.get("expert_id"))


class PaperTests(GuardrailTestCase):
    def test_structurally_invalid_expert_or_namespace_is_queued(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for subject, namespace in (([], "doi"), ({}, "doi"), (expert_id, []), (expert_id, {})):
                with self.subTest(subject=subject, namespace=namespace):
                    result = guardrails.link_paper(
                        subject,
                        [{"namespace": namespace, "value": "10.1234/test"}],
                        "published",
                        "in_scope",
                        evidence(),
                    )
                    self.assertEqual(result["status"], "paper_review_needed")
            self.assertEqual(guardrails.counts()["links"], 0)

    def test_doi_url_case_and_corroborated_pmid_alias_are_idempotent(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            proof = evidence("The DOI and PMID identify this expert's same neurology paper.")
            first = guardrails.link_paper(
                expert_id,
                [
                    {"namespace": "doi", "value": "https://doi.org/10.1234/SYNTHETIC.1"},
                    {"namespace": "pmid", "value": "12345678"},
                ],
                "published",
                "in_scope",
                proof,
            )
            self.assertEqual(first["status"], "linked")
            for identifier in (
                {"namespace": "doi", "value": "10.1234/synthetic.1"},
                {"namespace": "pmid", "value": "12345678"},
            ):
                with self.subTest(identifier=identifier):
                    duplicate = guardrails.link_paper(
                        expert_id, [identifier], "published", "in_scope", proof
                    )
                    self.assertEqual(duplicate["status"], "unchanged")

    def test_paper_version_must_be_explicit(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for version in (None, " unknown ", "", "   "):
                with self.subTest(version=version):
                    result = guardrails.link_paper(
                        expert_id,
                        [{"namespace": "doi", "value": "10.1234/test"}],
                        version,
                        "in_scope",
                        evidence("This expert authored a neurology paper."),
                    )
                    self.assertEqual(result["status"], "paper_review_needed")

    def test_conflicting_paper_aliases_cannot_merge_publications(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            proof = evidence("These identifiers locate this expert's neurology paper.")
            for number in (1, 2):
                result = guardrails.link_paper(
                    expert_id,
                    [
                        {"namespace": "doi", "value": "10.1234/synthetic." + str(number)},
                        {"namespace": "pmid", "value": str(12345670 + number)},
                    ],
                    "published",
                    "in_scope",
                    proof,
                )
                self.assertEqual(result["status"], "linked")
            conflict = guardrails.link_paper(
                expert_id,
                [
                    {"namespace": "doi", "value": "10.1234/synthetic.1"},
                    {"namespace": "pmid", "value": "12345672"},
                ],
                "published",
                "in_scope",
                proof,
            )
            self.assertEqual(conflict["status"], "paper_review_needed")
            for number in (1, 2):
                repeat = guardrails.link_paper(
                    expert_id,
                    [{"namespace": "pmid", "value": str(12345670 + number)}],
                    "published",
                    "in_scope",
                    proof,
                )
                self.assertEqual(repeat["status"], "unchanged")

    def test_uncertain_scope_is_queued_and_out_of_scope_is_excluded(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for scope, expected in (
                ("unknown", "scope_review_needed"),
                ("out_of_scope", "out_of_scope"),
            ):
                with self.subTest(scope=scope):
                    result = guardrails.link_paper(
                        expert_id,
                        [{"namespace": "doi", "value": "10.1234/test"}],
                        "published",
                        scope,
                        evidence("This paper's topic was assessed."),
                    )
                    self.assertEqual(result["status"], expected)

    def test_in_scope_claim_without_evidence_does_not_link(self):
        with self.open_guardrails() as guardrails:
            result = guardrails.link_paper(
                self.expert(guardrails),
                [{"namespace": "doi", "value": "10.1234/test"}],
                "published",
                "in_scope",
                {},
            )
            self.assertIn(result["status"], {"evidence_review_needed", "scope_review_needed"})

    def test_malformed_paper_identifier_entries_are_queued_without_crashing(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for identifiers in ([None], ["text"]):
                with self.subTest(identifiers=identifiers):
                    result = guardrails.link_paper(
                        expert_id,
                        identifiers,
                        "published",
                        "in_scope",
                        evidence("This expert authored a medical-neurology paper."),
                    )
                    self.assertEqual(result["status"], "paper_review_needed")


class EvidenceTests(GuardrailTestCase):
    def test_empty_or_untyped_affiliation_cannot_replace_known_value(self):
        known = {"institution": "Known Synthetic University"}
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.put_evidence(
                expert_id, "current_affiliation", known, evidence(validated_at="2026-12-01")
            )
            for value in (
                {"institution": []},
                {"institution": {}},
                {"institution": "   "},
                {"institution": True},
                {"institution": None, "status": "known"},
                {"comment": "Institution is unresolved"},
            ):
                with self.subTest(value=value):
                    result = guardrails.put_evidence(
                        expert_id, "current_affiliation", value, evidence()
                    )
                    self.assertEqual(result["status"], "evidence_review_needed")
                    self.assertEqual(
                        guardrails.get_evidence(expert_id, "current_affiliation")["value"], known
                    )
            self.assertEqual(guardrails.counts()["evidence_history"], 1)

    def test_contact_requires_an_actual_typed_contact_value(self):
        known = {"email": "synthetic@university.example"}
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            self.assertEqual(
                guardrails.put_evidence(
                    expert_id, "professional_contact", known, evidence(validated_at="2026-12-01")
                )["status"],
                "stored",
            )
            for value in (
                {"email": []},
                {"email": {}},
                {"email": "   "},
                {"verification_status": "unknown"},
                {"email": True},
            ):
                with self.subTest(value=value):
                    result = guardrails.put_evidence(
                        expert_id, "professional_contact", value, evidence()
                    )
                    self.assertEqual(result["status"], "evidence_review_needed")
                    self.assertEqual(
                        guardrails.get_evidence(expert_id, "professional_contact")["value"], known
                    )
            page = {"contact_page_url": "https://university.example/contact"}
            self.assertEqual(
                guardrails.put_evidence(expert_id, "professional_contact", page, evidence())[
                    "status"
                ],
                "stored",
            )

    def test_structurally_invalid_evidence_is_queued_without_mutation(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            cases = [
                (
                    expert_id,
                    "availability",
                    {"status": []},
                    direct_evidence(expert_id),
                    "medical-neurology",
                ),
                (
                    expert_id,
                    "afterquery_interest",
                    {"status": {}},
                    direct_evidence(expert_id),
                    "medical-neurology",
                ),
                (
                    expert_id,
                    "current_affiliation",
                    {"institution": "University"},
                    evidence(source_kind=[]),
                    "medical-neurology",
                ),
                (
                    expert_id,
                    "afterquery_interest",
                    {"status": "interested"},
                    direct_evidence(expert_id, source_kind={}),
                    "medical-neurology",
                ),
                (
                    expert_id,
                    "public_openness_signal",
                    {"status": "explicit_offer", "offer_scope": []},
                    evidence(),
                    "medical-neurology",
                ),
                (
                    [],
                    "current_affiliation",
                    {"institution": "University"},
                    evidence(),
                    "medical-neurology",
                ),
                (expert_id, [], {"institution": "University"}, evidence(), "medical-neurology"),
                (expert_id, "current_affiliation", {"institution": "University"}, evidence(), {}),
            ]
            for subject, field, value, proof, context in cases:
                with self.subTest(
                    subject=subject, field=field, value=value, proof=proof, context=context
                ):
                    result = guardrails.put_evidence(subject, field, value, proof, context)
                    self.assertEqual(result["status"], "evidence_review_needed")
            self.assertEqual(guardrails.counts()["evidence_history"], 0)

    def test_conditional_interest_requires_usable_wording(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for conditions in ("   ", [], {}, [""], {"compensation": " "}, True, 1):
                with self.subTest(conditions=conditions):
                    result = guardrails.put_evidence(
                        expert_id,
                        "afterquery_interest",
                        {"status": "conditional", "conditions": conditions},
                        direct_evidence(expert_id),
                    )
                    self.assertEqual(result["status"], "evidence_review_needed")
            valid = {
                "status": "conditional",
                "conditions": ["Paid projects only", "No weekend work"],
            }
            self.assertEqual(
                guardrails.put_evidence(
                    expert_id, "afterquery_interest", valid, direct_evidence(expert_id)
                )["status"],
                "stored",
            )
            self.assertEqual(
                guardrails.get_evidence(expert_id, "afterquery_interest")["value"], valid
            )

    def test_same_value_recache_cannot_erase_newer_source_chronology(self):
        current = {"institution": "Current Synthetic University"}
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                current,
                evidence(evidence_date="2026-11-30", validated_at="2026-12-01"),
            )
            for source_date in ("2026-10-01", None):
                with self.subTest(source_date=source_date):
                    recache = guardrails.put_evidence(
                        expert_id,
                        "current_affiliation",
                        current,
                        evidence(evidence_date=source_date, validated_at="2026-12-02"),
                    )
                    self.assertEqual(recache["status"], "evidence_review_needed")
        with self.open_guardrails() as guardrails:
            older = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Previous Synthetic University"},
                evidence(evidence_date="2026-11-01", validated_at=AS_OF),
            )
            self.assertEqual(older["status"], "evidence_review_needed")
            cached = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(cached["value"], current)
            self.assertEqual(cached["evidence"]["evidence_date"], "2026-11-30")
            self.assertEqual(guardrails.counts()["evidence_history"], 1)
            self.assertEqual(len(guardrails.review_items()), 3)

    def test_malformed_validity_does_not_replace_confirmed_state(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            original = {"status": "declined"}
            guardrails.put_evidence(
                expert_id, "afterquery_interest", original, direct_evidence(expert_id)
            )
            for invalid in ("", False, [], {}, 0):
                with self.subTest(invalid=invalid):
                    proposed = {"status": "interested", "valid_until": invalid}
                    result = guardrails.put_evidence(
                        expert_id,
                        "afterquery_interest",
                        proposed,
                        direct_evidence(expert_id, evidence_date="2026-12-07"),
                    )
                    self.assertEqual(result["status"], "evidence_review_needed")
                    self.assertEqual(
                        guardrails.get_evidence(expert_id, "afterquery_interest")["value"], original
                    )

    def test_refresh_interval_cannot_overflow_date_range(self):
        with self.assertRaisesRegex(ValueError, "supported date range"):
            self.open_guardrails(policy={"refresh_days": {"identity": 10**100}})

    def test_changed_older_institutional_claim_is_preserved_for_review(self):
        current = {"institution": "Current Synthetic University"}
        older = {"institution": "Previous Synthetic University"}
        proposed_proof = evidence(
            "The institutional profile has an older dated affiliation claim.",
            evidence_date="2026-10-01",
            validated_at=AS_OF,
        )
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            stored = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                current,
                evidence(evidence_date="2026-11-30", validated_at="2026-12-01"),
            )
            self.assertEqual(stored["status"], "stored")
            rejected = guardrails.put_evidence(
                expert_id, "current_affiliation", older, proposed_proof
            )
            self.assertEqual(rejected["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "current_affiliation")["value"], current
            )
        with self.open_guardrails() as guardrails:
            self.assertEqual(
                guardrails.get_evidence(expert_id, "current_affiliation")["value"], current
            )
            reviews = [
                item
                for item in guardrails.review_items()
                if item["payload"].get("expert_id") == expert_id
                and item["payload"].get("field") == "current_affiliation"
            ]
            self.assertEqual(len(reviews), 1)
            self.assertEqual(reviews[0]["payload"]["proposed_value"], older)
            self.assertEqual(reviews[0]["payload"]["proposed_evidence"], proposed_proof)

    def test_budget_only_policy_change_does_not_invalidate_fresh_evidence(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Synthetic University"},
                evidence(),
            )
            original = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(original["status"], "fresh")
        with self.open_guardrails(policy={"budgets": {"max_requests_per_run": 1}}) as guardrails:
            cached = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(cached["status"], "fresh")
            self.assertEqual(cached["next_check"], original["next_check"])
            self.assertEqual(cached["evidence"], original["evidence"])

    def test_refresh_policy_change_invalidates_previously_fresh_evidence(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            value = {"institution": "Synthetic University"}
            guardrails.put_evidence(expert_id, "current_affiliation", value, evidence())
            self.assertEqual(
                guardrails.get_evidence(expert_id, "current_affiliation")["status"], "fresh"
            )
        with self.open_guardrails(
            policy={"refresh_days": {"current_affiliation": 91}}
        ) as guardrails:
            cached = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(cached["status"], "stale")
            self.assertEqual(cached["value"], value)
            self.assertEqual(cached["evidence"]["validated_at"], AS_OF)

    def test_historical_paper_rechecked_today_cannot_replace_current_affiliation(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            current = {"institution": "Current Synthetic University"}
            stored = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                current,
                evidence(validated_at="2026-12-01"),
            )
            self.assertEqual(stored["status"], "stored")
            historical = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Previous Synthetic University"},
                evidence(
                    "A 2018 paper lists the expert's affiliation at publication time.",
                    source="https://journal.example.org/papers/historical",
                    source_kind="publication",
                    claim_scope="historical",
                    evidence_date="2018-01-01",
                    validated_at=AS_OF,
                ),
            )
            self.assertEqual(historical["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "current_affiliation")["value"], current
            )

    def test_missing_evidence_never_creates_current_affiliation(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            result = guardrails.put_evidence(
                expert_id, "current_affiliation", {"institution": "Synthetic University"}, {}
            )
            self.assertEqual(result["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "current_affiliation")["status"], "missing"
            )

    def test_reading_stale_cache_does_not_renew_it_even_after_restart(self):
        with self.open_guardrails(as_of="2026-08-01") as guardrails:
            expert_id = self.expert(guardrails, proof_date="2026-08-01")
            stored = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Synthetic University"},
                evidence(validated_at="2026-08-01"),
            )
            self.assertEqual(stored["status"], "stored")
        with self.open_guardrails() as guardrails:
            first = guardrails.get_evidence(expert_id, "current_affiliation")
            second = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(first["status"], "stale")
            self.assertEqual(second["status"], "stale")
            self.assertEqual(first["next_check"], second["next_check"])
            self.assertEqual(second["evidence"]["validated_at"], "2026-08-01")
        with self.open_guardrails() as guardrails:
            third = guardrails.get_evidence(expert_id, "current_affiliation")
            self.assertEqual(third["status"], "stale")
            self.assertEqual(third["next_check"], first["next_check"])

    def test_old_confirmation_is_not_refreshed_by_new_retrieval_date(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            result = guardrails.put_evidence(
                expert_id,
                "afterquery_interest",
                {"status": "interested"},
                direct_evidence(expert_id, evidence_date="2026-08-01", validated_at=AS_OF),
            )
            self.assertEqual(result["status"], "stored")
            record = guardrails.get_evidence(expert_id, "afterquery_interest")
            self.assertEqual(record["status"], "needs_reconfirmation")
            self.assertEqual(record["evidence"]["evidence_date"], "2026-08-01")

    def test_lab_openness_cannot_confirm_afterquery_interest(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            lab_page = evidence(
                "Our lab welcomes collaborations and consultation enquiries.",
                source_kind="institutional_profile",
                organization="Synthetic University",
                evidence_date="2026-12-01",
            )
            public = guardrails.put_evidence(
                expert_id,
                "public_openness_signal",
                {
                    "status": "explicit_offer",
                    "offer_scope": "lab_or_organization",
                    "summary": "Lab welcomes collaborations",
                },
                lab_page,
            )
            self.assertEqual(public["status"], "stored")
            interest = guardrails.put_evidence(
                expert_id, "afterquery_interest", {"status": "interested"}, lab_page
            )
            self.assertEqual(interest["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "afterquery_interest")["status"], "missing"
            )

    def test_confirmation_requires_matching_subject_organization_and_date(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            variants = [
                direct_evidence(expert_id, subject_id="different-expert"),
                direct_evidence(expert_id, organization="Another Organization"),
                direct_evidence(expert_id, organization=None),
                direct_evidence(expert_id, evidence_date=None),
                direct_evidence(expert_id, source_kind="public_profile"),
            ]
            for proof in variants:
                with self.subTest(proof=proof):
                    result = guardrails.put_evidence(
                        expert_id, "afterquery_interest", {"status": "interested"}, proof
                    )
                    self.assertEqual(result["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "afterquery_interest")["status"], "missing"
            )

    def test_application_confirms_interest_but_not_availability(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            proof = direct_evidence(expert_id, source_kind="expert_application")
            interest = guardrails.put_evidence(
                expert_id, "afterquery_interest", {"status": "interested"}, proof
            )
            self.assertEqual(interest["status"], "stored")
            availability = guardrails.put_evidence(
                expert_id, "availability", {"status": "available", "hours_per_week": 5}, proof
            )
            self.assertEqual(availability["status"], "evidence_review_needed")

    def test_explicit_public_offer_requires_individual_or_lab_scope(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            result = guardrails.put_evidence(
                expert_id,
                "public_openness_signal",
                {"status": "explicit_offer", "summary": "Consultation enquiries welcome"},
                evidence("An invitation exists but the offer's owner is not established."),
            )
            self.assertEqual(result["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "public_openness_signal")["status"], "missing"
            )

    def test_conditional_interest_cannot_omit_its_conditions(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            result = guardrails.put_evidence(
                expert_id,
                "afterquery_interest",
                {"status": "conditional"},
                direct_evidence(expert_id),
            )
            self.assertEqual(result["status"], "evidence_review_needed")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "afterquery_interest")["status"], "missing"
            )

    def test_interest_and_availability_use_different_refresh_windows(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            proof = direct_evidence(expert_id, evidence_date="2026-11-17")
            for field, value in (
                ("afterquery_interest", {"status": "interested"}),
                ("availability", {"status": "available", "hours_per_week": 5}),
            ):
                result = guardrails.put_evidence(expert_id, field, value, proof)
                self.assertEqual(result["status"], "stored")
            self.assertEqual(
                guardrails.get_evidence(expert_id, "afterquery_interest")["status"], "fresh"
            )
            self.assertEqual(
                guardrails.get_evidence(expert_id, "availability")["status"], "needs_reconfirmation"
            )

    def test_unknown_does_not_overwrite_verified_evidence(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            for field, known, unknown, proof in (
                (
                    "current_affiliation",
                    {"institution": "Synthetic University"},
                    {"status": "unknown"},
                    evidence(),
                ),
                (
                    "afterquery_interest",
                    {"status": "interested"},
                    {"status": "unknown"},
                    direct_evidence(expert_id),
                ),
            ):
                with self.subTest(field=field):
                    guardrails.put_evidence(expert_id, field, known, proof)
                    result = guardrails.put_evidence(expert_id, field, unknown, {})
                    self.assertEqual(result["status"], "preserved")
                    self.assertEqual(guardrails.get_evidence(expert_id, field)["value"], known)

    def test_confirmation_is_scoped_to_requested_research_context(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.put_evidence(
                expert_id,
                "afterquery_interest",
                {"status": "interested"},
                direct_evidence(expert_id),
                context="medical-neurology",
            )
            self.assertEqual(
                guardrails.get_evidence(
                    expert_id, "afterquery_interest", context="unrelated-project"
                )["status"],
                "missing",
            )


class BudgetTests(GuardrailTestCase):
    def test_malformed_work_identifiers_are_queued_without_reserving(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            for args in (
                ([], "task", expert_id),
                ("run-one", {}, expert_id),
                ("run-one", "task", []),
            ):
                with self.subTest(args=args):
                    self.assertEqual(
                        guardrails.reserve_request(*args, quoted_cost_units=1)["status"],
                        "review_needed",
                    )
            for field, context in (([], "medical-neurology"), ("current_affiliation", {})):
                with self.subTest(field=field, context=context):
                    result = guardrails.reserve_field_research(
                        "run-one", expert_id, field, context, quoted_cost_units=1
                    )
                    self.assertEqual(result["status"], "review_needed")
            self.assertEqual(guardrails.counts()["requests"], 0)

    def test_concurrent_connections_cannot_overspend_last_run_reservation(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
        ready = Barrier(2, timeout=10)

        def compete(task):
            with self.open_guardrails(policy=policy) as guardrails:
                ready.wait()
                return self.reserve(guardrails, task, expert_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(compete, ["competing-task-one", "competing-task-two"]))
        self.assertCountEqual([result["status"] for result in results], ["reserved", "deferred"])

    def test_fresh_field_cache_avoids_spending_request_budget(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            stored = guardrails.put_evidence(
                expert_id,
                "current_affiliation",
                {"institution": "Synthetic University"},
                evidence(),
            )
            self.assertEqual(stored["status"], "stored")
            cached = guardrails.reserve_field_research(
                "run-one", expert_id, "current_affiliation", quoted_cost_units=1
            )
            self.assertEqual(cached["status"], "cached")
            self.assertNotIn("reservation_id", cached)
            self.assertEqual(
                self.reserve(guardrails, "another-task", expert_id)["status"], "reserved"
            )

    def test_protected_fields_require_confirmation_instead_of_public_research(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            for field, value in (
                ("afterquery_interest", {"status": "interested"}),
                ("availability", {"status": "available"}),
            ):
                with self.subTest(field=field):
                    missing = guardrails.reserve_field_research(
                        "run-one", expert_id, field, quoted_cost_units=1
                    )
                    self.assertEqual(missing["status"], "review_needed")
                    self.assertNotIn("reservation_id", missing)
                    guardrails.put_evidence(
                        expert_id,
                        field,
                        value,
                        direct_evidence(expert_id, evidence_date="2026-08-01"),
                    )
                    stale = guardrails.reserve_field_research(
                        "run-one", expert_id, field, quoted_cost_units=1
                    )
                    self.assertEqual(stale["status"], "review_needed")
                    self.assertNotIn("reservation_id", stale)
            self.assertEqual(
                self.reserve(guardrails, "another-task", expert_id)["status"], "reserved"
            )

    def test_initial_sourcing_and_unresolved_candidates_consume_run_budget(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            guardrails.start_run("run-one")
            sourcing = self.reserve(guardrails, "source-paper", "paper:pmid:123")
            self.assertEqual(sourcing["status"], "reserved")
            candidate = self.reserve(guardrails, "resolve-author", "candidate:pmid:123:author:1")
            self.assertEqual(candidate["status"], "deferred")
            guardrails.start_run("run-two")
            initial_identity = self.reserve(
                guardrails, "resolve-author", "candidate:pmid:123:author:1", run="run-two"
            )
            self.assertEqual(initial_identity["status"], "reserved")

    def test_completed_and_in_progress_work_are_not_replayed_after_restart(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            completed = self.reserve(guardrails, "completed-task", expert_id)
            pending = self.reserve(guardrails, "pending-task", expert_id)
            self.assertEqual(completed["status"], "reserved")
            self.assertEqual(pending["status"], "reserved")
            guardrails.finish_request(completed["reservation_id"], "completed", {"found": True})
        with self.open_guardrails() as guardrails:
            guardrails.start_run("run-one")
            self.assertEqual(
                self.reserve(guardrails, "completed-task", expert_id)["status"], "already_completed"
            )
            self.assertEqual(
                self.reserve(guardrails, "pending-task", expert_id)["status"], "in_progress"
            )

    def test_failed_request_retry_is_charged_and_attempt_limit_persists(self):
        with self.open_guardrails() as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            first = self.reserve(guardrails, expert_id=expert_id)
            self.assertEqual(first["status"], "reserved")
            guardrails.finish_request(first["reservation_id"], "failed")
        with self.open_guardrails() as guardrails:
            guardrails.start_run("run-one")
            second = self.reserve(guardrails, expert_id=expert_id)
            self.assertEqual(second["status"], "reserved")
            self.assertNotEqual(second["reservation_id"], first["reservation_id"])
            guardrails.finish_request(second["reservation_id"], "failed")
        with self.open_guardrails() as guardrails:
            self.assertEqual(self.reserve(guardrails, expert_id=expert_id)["status"], "deferred")

    def test_run_budget_cannot_be_reset_by_restarting_same_run(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            first = self.reserve(guardrails, expert_id=expert_id)
            self.assertEqual(first["status"], "reserved")
            guardrails.finish_request(first["reservation_id"], "completed")
        with self.open_guardrails(policy=policy) as guardrails:
            guardrails.start_run("run-one")
            self.assertEqual(
                self.reserve(guardrails, "another-task", expert_id)["status"], "deferred"
            )

    def test_failures_consume_request_budget(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            first = self.reserve(guardrails, expert_id=expert_id)
            guardrails.finish_request(first["reservation_id"], "failed")
            self.assertEqual(self.reserve(guardrails, expert_id=expert_id)["status"], "deferred")

    def test_expert_request_limit_does_not_block_a_different_expert(self):
        policy = {"budgets": {"max_requests_per_expert": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            first_expert, second_expert = self.expert(guardrails, 1), self.expert(guardrails, 2)
            guardrails.start_run("run-one")
            self.assertEqual(self.reserve(guardrails, "first", first_expert)["status"], "reserved")
            self.assertEqual(self.reserve(guardrails, "second", first_expert)["status"], "deferred")
            self.assertEqual(self.reserve(guardrails, "third", second_expert)["status"], "reserved")

    def test_unique_expert_limit_allows_existing_expert_followup(self):
        policy = {"budgets": {"max_unique_experts_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            first_expert, second_expert = self.expert(guardrails, 1), self.expert(guardrails, 2)
            guardrails.start_run("run-one")
            self.assertEqual(self.reserve(guardrails, "first", first_expert)["status"], "reserved")
            self.assertEqual(
                self.reserve(guardrails, "second", second_expert)["status"], "deferred"
            )
            self.assertEqual(
                self.reserve(guardrails, "followup", first_expert)["status"], "reserved"
            )

    def test_cost_limit_is_reserved_before_request_and_persists(self):
        policy = {"budgets": {"max_cost_units_per_run": 3}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            first = self.reserve(guardrails, "first", expert_id, cost=2)
            self.assertEqual(first["status"], "reserved")
            guardrails.finish_request(first["reservation_id"], "failed")
        with self.open_guardrails(policy=policy) as guardrails:
            self.assertEqual(
                self.reserve(guardrails, "second", expert_id, cost=2)["status"], "deferred"
            )
            self.assertEqual(
                self.reserve(guardrails, "third", expert_id, cost=1)["status"], "reserved"
            )

    def test_unknown_price_requires_review_without_consuming_request_budget(self):
        policy = {"budgets": {"max_requests_per_run": 1}}
        with self.open_guardrails(policy=policy) as guardrails:
            expert_id = self.expert(guardrails)
            guardrails.start_run("run-one")
            unknown = self.reserve(guardrails, "unknown-price", expert_id, cost=None)
            self.assertEqual(unknown["status"], "deferred")
            self.assertNotIn("reservation_id", unknown)
        with self.open_guardrails(policy=policy) as guardrails:
            reviews = guardrails.review_items()
            self.assertTrue(any("Unknown pricing" in item["reason"] for item in reviews))
            known = self.reserve(guardrails, "known-price", expert_id, cost=1)
            self.assertEqual(known["status"], "reserved")


if __name__ == "__main__":
    unittest.main()
