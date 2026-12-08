"""Pure, offline Clay enrichment checkpoint. No transport or external writes.

Inputs are reviewed research assertions and explicitly synthetic responses. This
validates their consistency; it does not itself establish source truth or perform
email verification. The JSON contract is internal, not Clay's API schema.
"""

import hashlib
import json
import re
from copy import deepcopy
from datetime import date
from importlib.resources import files

from .research_guardrails import normalize_identifier

CONTRACT = json.loads(
    files("afterquery_sourcing")
    .joinpath("data/clay-enrichment-contract.json")
    .read_text(encoding="utf-8")
)
PROTECTED_FIELDS = {
    "recruiter_owner",
    "recruiter_notes",
    "outreach_history",
    "opt_out_or_suppression",
    "human_review_decision",
    "availability",
    "afterquery_interest",
}


def _hash(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Explicit ISO date required")
    return date.fromisoformat(value)


def _fresh(value, as_of, days):
    try:
        checked, today = _date(value), _date(as_of)
        return checked <= today and (today - checked).days < days
    except (ValueError, TypeError):
        return False


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _unexpired(value, as_of):
    if value.get("valid_until") is None:
        return True
    try:
        return _date(as_of) < _date(value["valid_until"])
    except (TypeError, ValueError):
        return False


def _ids(items, verified=False):
    if not isinstance(items, list) or not items:
        raise ValueError("Corroborated identifiers required")
    result = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Identifier must be a structured record")
        namespace = item.get("namespace", item.get("type", ""))
        if not isinstance(namespace, str):
            raise ValueError("Invalid identifier namespace")
        namespace = namespace.lower()
        if namespace not in {"orcid", "openalex", "semantic_scholar"}:
            raise ValueError("Unsupported person identifier")
        if verified and (
            item.get("verified") is not True
            or not _text(item.get("source", item.get("source_url")))
        ):
            raise ValueError("Identifiers need source-backed verification")
        result.add((namespace, normalize_identifier(namespace, item.get("value"))))
    if len(result) != len({namespace for namespace, _ in result}):
        raise ValueError("Conflicting identifiers")
    return result


def _proof(value, as_of):
    return (
        isinstance(value, dict)
        and _text(value.get("source"))
        and _text(value.get("statement"))
        and _fresh(value.get("validated_at"), as_of, CONTRACT["policy"]["contact_freshness_days"])
        and _unexpired(value, as_of)
    )


def _bound(value, request, required=False):
    if not isinstance(value, dict):
        return False
    if (required or "expert_id" in value) and value.get("expert_id") != request["expert_id"]:
        return False
    if required or "identifiers" in value:
        try:
            return _ids(value.get("identifiers")) == _ids(request["author_identifiers"])
        except (ValueError, TypeError):
            return False
    return True


def prepare_request(profile, as_of):
    """Prepare data only; a disabled connection never sends or charges anything."""
    _date(as_of)
    if not isinstance(profile, dict):
        return {"status": "identity_review_needed", "blockers": ["Structured profile required"]}
    gate = profile.get("automation_gate") or {}
    if (
        not isinstance(gate, dict)
        or gate.get("identity_resolution_status") not in ("created", "matched")
        or profile.get("identity_status") != "corroborated"
        or not _text(profile.get("expert_id"))
    ):
        return {
            "status": "identity_review_needed",
            "blockers": [
                "Canonical identity and deduplication checks must pass before Clay enrichment"
            ],
        }
    try:
        identifiers = _ids(profile.get("author_identifiers"), verified=True)
    except (ValueError, TypeError) as exc:
        return {"status": "identity_review_needed", "blockers": [str(exc)]}
    affiliation, domain = profile.get("current_affiliation"), profile.get("institution_domain")
    days = CONTRACT["policy"]["input_affiliation_freshness_days"]
    if (
        not _text(profile.get("candidate_name"))
        or not isinstance(affiliation, dict)
        or not isinstance(domain, dict)
    ):
        return {
            "status": "input_review_needed",
            "blockers": ["Name, current affiliation and sourced institutional domain required"],
        }
    if (
        not _text(affiliation.get("institution"))
        or not _text(affiliation.get("source_url"))
        or not _fresh(affiliation.get("checked_date"), as_of, days)
        or not _text(domain.get("source_url"))
        or not _fresh(domain.get("checked_date"), as_of, days)
        or not isinstance(domain.get("value"), str)
        or not re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}", domain["value"]
        )
    ):
        return {
            "status": "input_review_needed",
            "blockers": ["Current, source-supported affiliation/domain inputs required"],
        }
    known = profile.get("professional_contact")
    if known is not None and not isinstance(known, dict):
        return {
            "status": "input_review_needed",
            "blockers": ["Known contact must be a structured record"],
        }
    known = known or {}
    if any(known.get(key) is not None and not _text(known[key]) for key in ("email", "source_url")):
        return {
            "status": "input_review_needed",
            "blockers": ["Known contact email/source must be text"],
        }
    request = {
        "contract_version": CONTRACT["schema_version"],
        "expert_id": profile["expert_id"],
        "full_name": profile["candidate_name"],
        "author_identifiers": [{"namespace": n, "value": v} for n, v in sorted(identifiers)],
        "current_institution": affiliation["institution"],
        "institution_domain": domain["value"].lower(),
        "affiliation_source": affiliation["source_url"],
        "domain_source": domain["source_url"],
        "known_public_email": known.get("email") if known.get("source_url") else None,
        "known_email_source": known.get("source_url") if known.get("email") else None,
        "requested_fields": CONTRACT["requested_fields"],
        "policy": CONTRACT["policy"],
    }
    request["request_fingerprint"] = _hash(request)
    return {"status": "ready", "request": deepcopy(request)}


def _validate(request, response, as_of):
    """Return validation reasons, retaining ownership and deliverability separately."""
    if not isinstance(response, dict) or response.get("mode") != "mock":
        return ["Only explicitly supplied mock responses are accepted"]
    try:
        _hash(response)
    except (ValueError, TypeError):
        return ["Mock response must contain finite JSON values"]
    if (
        response.get("expert_id") != request["expert_id"]
        or response.get("request_fingerprint") != request["request_fingerprint"]
    ):
        return ["Result belongs to another expert or obsolete input snapshot"]
    if response.get("status") != "completed":
        return ["Enrichment did not complete with an unambiguous result"]
    if not _fresh(
        response.get("enriched_at"), as_of, CONTRACT["policy"]["contact_freshness_days"]
    ) or not _unexpired(response, as_of):
        return ["Enrichment result is stale, undated or future-dated"]
    person = response.get("person_match")
    if (
        not isinstance(person, dict)
        or person.get("status") != "matched"
        or not _proof(person.get("evidence"), as_of)
        or not _bound(person, request)
        or not _bound(person.get("evidence"), request)
    ):
        return ["Source-backed person match required; name/domain alone is insufficient"]
    try:
        if _ids(person.get("identifiers")) != _ids(request["author_identifiers"]):
            return ["Returned identifiers conflict with the corroborated person"]
    except (ValueError, TypeError):
        return ["Missing or conflicting returned person identifiers"]
    contact = response.get("work_email")
    if not isinstance(contact, dict):
        return ["No professional email found"]
    email = contact.get("email")
    if not isinstance(email, str) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return ["A complete professional email is required"]
    local, domain = email.lower().rsplit("@", 1)
    if domain != request["institution_domain"] and not domain.endswith(
        "." + request["institution_domain"]
    ):
        return ["Email domain conflicts with the sourced current institution; review required"]
    if local in {
        "info",
        "contact",
        "support",
        "admin",
        "office",
        "department",
        "admissions",
        "inquiries",
        "enquiries",
        "lab",
    }:
        return ["Shared role address is not an individual contact"]
    if (
        contact.get("type") != "professional"
        or contact.get("origin") not in ("published", "provider_sourced")
        or not _text(contact.get("source"))
    ):
        return ["Guessed, personal or unsourced email cannot pass"]
    ownership = contact.get("ownership_evidence")
    if (
        not _proof(ownership, as_of)
        or not _bound(ownership, request, required=True)
        or str(ownership.get("email", "")).lower() != email.lower()
    ):
        return ["Evidence must link this exact email to the corroborated expert"]
    verification = contact.get("verification")
    if (
        not isinstance(verification, dict)
        or verification.get("status") != "valid"
        or str(verification.get("email", "")).lower() != email.lower()
        or not _text(verification.get("provider"))
        or not _text(verification.get("source_reference"))
        or not _fresh(
            verification.get("verified_at"), as_of, CONTRACT["policy"]["contact_freshness_days"]
        )
        or not _unexpired(verification, as_of)
    ):
        return [
            "Fresh explicit verification for this exact email required; catch-all/unknown is not accepted"
        ]
    return []


def enrich_placeholder(profile, as_of, mock_response=None, cached_result=None):
    """Validate a synthetic result or reuse a fresh match without external calls.

    A missing response returns ``not_run``. A passing fixture returns
    ``completed_mock`` and remains explicitly unexecuted.
    """
    prepared = prepare_request(profile, as_of)
    output = {
        "mode": "placeholder_only",
        "execution_status": "not_executed",
        "status": "not_run",
        "live_calls": 0,
        "cache_hit": False,
        "request": None,
        "result": None,
        "result_fingerprint": None,
    }
    if prepared["status"] != "ready":
        return output | {"gate_status": prepared["status"], "blockers": prepared["blockers"]}
    request = prepared["request"]
    output["request"] = request
    if (
        isinstance(cached_result, dict)
        and cached_result.get("status") == "completed_mock"
        and cached_result.get("mode") == "placeholder_only"
    ):
        cached = cached_result.get("result")
        if (
            cached
            and not _validate(request, cached, as_of)
            and cached_result.get("result_fingerprint") == _hash(cached)
        ):
            return output | {
                "status": "completed_mock",
                "result": deepcopy(cached),
                "result_fingerprint": _hash(cached),
                "cache_hit": True,
                "blockers": [],
            }
    if mock_response is None:
        return output | {"blockers": ["Clay connection is a placeholder; no enrichment was run"]}
    reasons = _validate(request, mock_response, as_of)
    if reasons:
        status = "review_needed"
        if (
            isinstance(mock_response, dict)
            and mock_response.get("mode") == "mock"
            and mock_response.get("expert_id") == request["expert_id"]
            and mock_response.get("request_fingerprint") == request["request_fingerprint"]
        ):
            if mock_response.get("status") == "failed":
                status = "failed_mock"
            elif mock_response.get("status") == "no_match":
                status = "no_match_mock"
        return output | {"status": status, "blockers": reasons}
    # No unrecognized top-level provider fields can influence recruiting state.
    result = {
        key: deepcopy(mock_response[key])
        for key in (
            "mode",
            "status",
            "expert_id",
            "request_fingerprint",
            "enriched_at",
            "person_match",
            "work_email",
        )
    }
    if "valid_until" in mock_response:
        result["valid_until"] = mock_response["valid_until"]
    return output | {
        "status": "completed_mock",
        "result": result,
        "result_fingerprint": _hash(result),
        "blockers": [],
    }


def propose_crm_handoff(profile, enrichment, as_of, mock_lookup=None, human_review=None):
    """Propose changes only after exact-result review and a current mock CRM lookup.

    The returned dictionary contains the proposed action or blocking reason.
    Neither the input record nor any external service is modified.
    """
    base = {
        "mode": "placeholder_only",
        "execution_status": "not_executed",
        "remote_record_id": None,
        "mock_record_id": None,
        "proposed_field_changes": {},
    }
    prepared = prepare_request(profile, as_of)
    if prepared["status"] != "ready":
        return base | {
            "proposed_action": "identity_review_needed",
            "reason": "Research inputs/identity are not ready for enrichment and handoff",
        }
    request = prepared["request"]
    result = enrichment.get("result") if isinstance(enrichment, dict) else None
    if (
        not result
        or enrichment.get("mode") != "placeholder_only"
        or enrichment.get("status") != "completed_mock"
        or _validate(request, result, as_of)
        or enrichment.get("result_fingerprint") != _hash(result)
    ):
        return base | {
            "proposed_action": "enrichment_required",
            "reason": "Completed current enrichment for this exact expert is required",
        }
    if not isinstance(mock_lookup, dict) or mock_lookup.get("mode") != "mock":
        return base | {
            "proposed_action": "lookup_required",
            "reason": "Supply a mock CRM lookup; a local identity match does not prove external absence",
        }
    try:
        _hash(mock_lookup)
    except (ValueError, TypeError):
        return base | {
            "proposed_action": "lookup_required",
            "reason": "CRM lookup must contain finite JSON values",
        }
    if (
        mock_lookup.get("expert_id") != request["expert_id"]
        or mock_lookup.get("request_fingerprint") != request["request_fingerprint"]
        or not _fresh(
            mock_lookup.get("checked_at"), as_of, CONTRACT["policy"]["crm_lookup_freshness_days"]
        )
        or not _unexpired(mock_lookup, as_of)
    ):
        return base | {
            "proposed_action": "lookup_required",
            "reason": "CRM lookup must be current and bound to this exact expert/input snapshot, including no-match results",
        }
    records = mock_lookup.get("records")
    if not isinstance(records, list) or not (
        (mock_lookup.get("status") == "no_match" and not records)
        or (
            mock_lookup.get("status") == "matched"
            and len(records) == 1
            and isinstance(records[0], dict)
        )
    ):
        return base | {
            "proposed_action": "identity_review_needed",
            "reason": "CRM lookup is conflicting or ambiguous",
        }
    record = records[0] if records else None
    if record is not None:
        try:
            matches = (
                isinstance(record, dict)
                and _text(record.get("mock_record_id"))
                and _proof(record.get("identity_evidence"), as_of)
                and _bound(record, request)
                and _bound(record.get("identity_evidence"), request)
                and _ids(record.get("author_identifiers")) == _ids(request["author_identifiers"])
            )
        except (ValueError, TypeError):
            matches = False
        if not matches:
            return base | {
                "proposed_action": "identity_review_needed",
                "reason": "CRM identity needs a corroborated identifier match, never just email/name",
            }
        base["mock_record_id"] = record["mock_record_id"]
    if (
        not isinstance(human_review, dict)
        or human_review.get("mode") != "mock"
        or human_review.get("approved") is not True
        or human_review.get("result_fingerprint") != enrichment["result_fingerprint"]
    ):
        return base | {
            "proposed_action": "human_review_required",
            "reason": "Review must cover this exact enrichment result",
        }
    found = result["work_email"]
    contact = {
        "email": found["email"],
        "source": found["source"],
        "checked_date": result["enriched_at"],
        "verification": deepcopy(found["verification"]),
        "ownership_evidence": deepcopy(found["ownership_evidence"]),
        "provenance": "mock_fixture_only",
    }
    metadata = {
        "status": "completed_mock",
        "request_fingerprint": request["request_fingerprint"],
        "result_fingerprint": enrichment["result_fingerprint"],
        "enriched_at": result["enriched_at"],
        "execution_status": "not_executed",
    }
    changes = {"professional_contact": contact, "clay_enrichment": metadata}
    if record:
        existing = record.get("professional_contact")
        if existing is not None and not isinstance(existing, dict):
            return base | {
                "proposed_action": "contact_review_needed",
                "reason": "Existing contact data requires review",
            }
        if existing:
            if any(
                key in existing and not _text(existing[key]) for key in ("source", "source_url")
            ):
                return base | {
                    "proposed_action": "contact_review_needed",
                    "reason": "Existing contact source is malformed",
                }
            if existing.get("email") is not None and not _text(existing["email"]):
                return base | {
                    "proposed_action": "contact_review_needed",
                    "reason": "Existing contact email is malformed",
                }
            if existing.get("email") and existing["email"].lower() != found["email"].lower():
                return base | {
                    "proposed_action": "contact_review_needed",
                    "reason": "Do not silently overwrite a different existing contact",
                }
            if "checked_date" in existing:
                try:
                    if _date(existing["checked_date"]) > _date(result["enriched_at"]):
                        return base | {
                            "proposed_action": "contact_review_needed",
                            "reason": "Existing contact evidence is newer than the proposal",
                        }
                except (ValueError, TypeError):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing contact date is malformed",
                    }
            if "verification" in existing:
                verification = existing["verification"]
                if (
                    not isinstance(verification, dict)
                    or not _text(existing.get("email"))
                    or not _text(verification.get("email"))
                    or verification["email"].lower() != found["email"].lower()
                    or not _text(verification.get("status"))
                    or not _text(verification.get("provider"))
                    or not _text(verification.get("source_reference"))
                ):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing verification must be complete and bind to this exact email",
                    }
                try:
                    old_date = _date(verification.get("verified_at"))
                    new_date = _date(found["verification"]["verified_at"])
                    expiry = (
                        _date(verification["valid_until"])
                        if verification.get("valid_until") is not None
                        else None
                    )
                    if old_date > _date(as_of):
                        raise ValueError("Future verification date")
                except (ValueError, TypeError):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing verification dates are malformed",
                    }
                if old_date > new_date or (
                    old_date == new_date
                    and verification["status"] != found["verification"]["status"]
                ):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing verification is newer or conflicts on the same date",
                    }
                if (
                    old_date == new_date
                    and (expiry is None or _date(as_of) < expiry)
                    and verification != found["verification"]
                ):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Do not replace different current verification evidence from the same date",
                    }
            if "ownership_evidence" in existing:
                ownership = existing["ownership_evidence"]
                if (
                    not isinstance(ownership, dict)
                    or not _bound(ownership, request, required=True)
                    or not _text(ownership.get("email"))
                    or ownership["email"].lower() != found["email"].lower()
                    or not _text(ownership.get("source"))
                    or not _text(ownership.get("statement"))
                ):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing ownership evidence is malformed or conflicts with this expert",
                    }
                try:
                    old_date = _date(ownership.get("validated_at"))
                    if ownership.get("valid_until") is not None:
                        _date(ownership["valid_until"])
                    if old_date > _date(found["ownership_evidence"]["validated_at"]):
                        return base | {
                            "proposed_action": "contact_review_needed",
                            "reason": "Existing ownership evidence is newer than the proposal",
                        }
                except (ValueError, TypeError):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "Existing ownership evidence dates are malformed",
                    }
            # Retain contact annotations and other fields this step does not own.
            contact = deepcopy(existing) | contact
            changes["professional_contact"] = contact
            if contact == existing:
                changes.pop("professional_contact")
        old_metadata = record.get("clay_enrichment")
        if old_metadata is not None and not isinstance(old_metadata, dict):
            return base | {
                "proposed_action": "contact_review_needed",
                "reason": "Existing enrichment metadata is malformed",
            }
        if (
            isinstance(old_metadata, dict)
            and old_metadata.get("status") == "completed_mock"
            and not old_metadata.get("enriched_at")
        ):
            return base | {
                "proposed_action": "contact_review_needed",
                "reason": "Existing completed enrichment needs a check date",
            }
        if old_metadata == metadata:
            changes.pop("clay_enrichment")
        elif isinstance(old_metadata, dict) and old_metadata.get("enriched_at"):
            try:
                if _date(old_metadata["enriched_at"]) > _date(as_of):
                    raise ValueError("Future existing enrichment date")
                if _date(old_metadata["enriched_at"]) > _date(result["enriched_at"]):
                    return base | {
                        "proposed_action": "contact_review_needed",
                        "reason": "New proposal is older than the existing enrichment snapshot",
                    }
            except (TypeError, ValueError):
                return base | {
                    "proposed_action": "contact_review_needed",
                    "reason": "Existing enrichment metadata needs date review",
                }
    else:
        changes.update(
            {
                "expert_id": request["expert_id"],
                "full_name": request["full_name"],
                "author_identifiers": deepcopy(request["author_identifiers"]),
                "identity_status": "corroborated",
                "current_affiliation": deepcopy(profile["current_affiliation"]),
                "research_review_status": "ready_for_human_review",
            }
        )
    assert not PROTECTED_FIELDS.intersection(changes)
    return base | {
        "proposed_action": ("update" if changes else "unchanged") if record else "insert",
        "proposed_field_changes": changes,
        "proposal_key": _hash(
            {
                "request": request["request_fingerprint"],
                "result": enrichment["result_fingerprint"],
                "lookup": mock_lookup,
                "changes": changes,
            }
        ),
        "preserved_fields": sorted(PROTECTED_FIELDS),
        "reason": "Mock-only proposal; no CRM write or outreach",
    }
