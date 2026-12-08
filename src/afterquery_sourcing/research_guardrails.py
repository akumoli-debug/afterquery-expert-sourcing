"""Local checkpoints for one research agent. No model, network, CRM or Snowflake calls.

Evidence and identifier verification are supplied assertions from a reviewed research
step; this module validates their structure and consistency, not the truth of a URL.
SQLite holds only local state. A future executor must use these gates for every
operation; this module is not a deployed Clay integration.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from importlib.resources import files

DEFAULT_POLICY = json.loads(
    files("afterquery_sourcing").joinpath("data/research-policy.json").read_text(encoding="utf-8")
)
PROTECTED = {"afterquery_interest", "availability"}
FIELDS = {"current_affiliation", "professional_contact", "public_openness_signal"} | PROTECTED


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("An explicit ISO date is required")
    return date.fromisoformat(value)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _conditions(value):
    """Conditions need actual wording, including each structured condition."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value) and all(_conditions(item) for item in value)
    if isinstance(value, dict):
        return bool(value) and all(_text(key) and _conditions(item) for key, item in value.items())
    return False


def _name_key(value):
    plain = unicodedata.normalize("NFKD", value).casefold()
    tokens = re.findall(r"[a-z]+", plain)
    # Conservative review-only blocking key: middle initials should not hide a
    # possible duplicate. This key NEVER authorizes merging two people.
    return tokens[0][0] + ":" + tokens[-1] if tokens else ""


def normalize_identifier(namespace, value):
    """Namespace-qualified IDs only; display names and emails are never keys."""
    if not isinstance(namespace, str) or not isinstance(value, str):
        raise ValueError("Identifier value must be text")
    text = value.strip()
    if namespace == "orcid":
        text = re.sub(r"^https?://orcid\.org/", "", text, flags=re.I).rstrip("/")
        digits = text.replace("-", "").upper()
        if not re.fullmatch(r"[0-9]{15}[0-9X]", digits):
            raise ValueError("Invalid ORCID")
        total = 0
        for digit in digits[:15]:
            total = (total + int(digit)) * 2
        check = (12 - total % 11) % 11
        if digits[-1] != ("X" if check == 10 else str(check)):
            raise ValueError("Invalid ORCID checksum")
        return "-".join(digits[i : i + 4] for i in range(0, 16, 4))
    if namespace == "openalex":
        text = re.sub(r"^https?://openalex\.org/", "", text, flags=re.I).upper()
        if re.fullmatch(r"A[1-9][0-9]*", text):
            return text
    elif namespace == "semantic_scholar":
        if re.fullmatch(r"[1-9][0-9]*", text):
            return text
    elif namespace == "doi":
        text = re.sub(r"^https?://(?:dx\.)?doi\.org/|^doi:\s*", "", text, flags=re.I).lower()
        if re.fullmatch(r"10\.\d{4,9}/\S+", text):
            return text
    elif namespace == "pmid":
        text = re.sub(r"^pmid:\s*", "", text, flags=re.I)
        if re.fullmatch(r"[1-9][0-9]*", text):
            return text
    raise ValueError("Unsupported or malformed identifier")


class Guardrails:
    """Persist evidence and request reservations in a local SQLite checkpoint.

    Use one instance per thread and close it with a context manager. ``as_of``
    is an explicit ISO date, so callers control freshness during replay. Methods
    return status dictionaries; a queued review is not permission to continue.
    """

    def __init__(self, db_path, as_of, policy=None):
        self.today = _date(as_of)
        self.policy = deepcopy(DEFAULT_POLICY)
        for key, value in (policy or {}).items():
            if isinstance(value, dict) and isinstance(self.policy.get(key), dict):
                self.policy[key].update(value)
            else:
                self.policy[key] = value
        for value in self.policy["refresh_days"].values():
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError("Refresh intervals must be positive whole days")
            if value > (date.max - self.today).days:
                raise ValueError("Refresh deadline exceeds the supported date range")
        for key, value in self.policy["budgets"].items():
            if key == "max_cost_units_per_run":
                if value is not None and self._cost(value) < 0:
                    raise ValueError("Invalid cost cap")
            elif not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("Request limits must be nonnegative integers")
        # Invalidate on evidence-rule changes, not on unrelated budget changes.
        evidence_policy = {k: self.policy[k] for k in ("policy_version", "refresh_days")}
        self.policy_key = hashlib.sha256(_json(evidence_policy).encode()).hexdigest()
        self.db = sqlite3.connect(str(db_path), timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS experts (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS expert_ids (
                namespace TEXT,
                value TEXT,
                owner TEXT NOT NULL REFERENCES experts(id),
                evidence TEXT NOT NULL,
                PRIMARY KEY(namespace, value)
            );
            CREATE TABLE IF NOT EXISTS papers (id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS paper_ids (
                namespace TEXT,
                value TEXT,
                owner TEXT NOT NULL REFERENCES papers(id),
                PRIMARY KEY(namespace, value)
            );
            CREATE TABLE IF NOT EXISTS links (
                expert_id TEXT REFERENCES experts(id),
                paper_id TEXT REFERENCES papers(id),
                version TEXT,
                evidence TEXT NOT NULL,
                PRIMARY KEY(expert_id, paper_id, version)
            );
            CREATE TABLE IF NOT EXISTS evidence_history (
                id INTEGER PRIMARY KEY,
                expert_id TEXT REFERENCES experts(id),
                field TEXT,
                context TEXT,
                policy TEXT,
                value TEXT,
                evidence TEXT,
                validated_at TEXT,
                effective_date TEXT
            );
            CREATE INDEX IF NOT EXISTS evidence_lookup
                ON evidence_history(expert_id, field, context, id);
            CREATE TABLE IF NOT EXISTS review_queue (
                key TEXT PRIMARY KEY,
                status TEXT,
                reason TEXT,
                payload TEXT
            );
            CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, policy TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS requests (
                id TEXT PRIMARY KEY,
                run_id TEXT REFERENCES runs(id),
                task_id TEXT,
                expert_id TEXT,
                attempt INTEGER,
                status TEXT,
                cost TEXT,
                result TEXT,
                UNIQUE(run_id, task_id, attempt)
            );
        """)

    @staticmethod
    def _cost(value):
        try:
            if isinstance(value, bool):
                raise ValueError("Invalid cost")
            amount = Decimal(str(value))
            if not amount.is_finite() or amount < 0:
                raise ValueError("Invalid cost")
            return amount
        except InvalidOperation as exc:
            raise ValueError("Invalid cost") from exc

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _review(self, status, reason, payload):
        key = hashlib.sha256(_json([status, reason, payload]).encode()).hexdigest()
        self.db.execute(
            "INSERT OR IGNORE INTO review_queue VALUES(?,?,?,?)",
            (key, status, reason, _json(payload)),
        )
        return {"status": status, "reason": reason, "expert_id": None}

    def review_items(self):
        return [
            dict(row) | {"payload": json.loads(row["payload"])}
            for row in self.db.execute("SELECT * FROM review_queue ORDER BY key")
        ]

    def _support(self, evidence, ttl=None):
        if not isinstance(evidence, dict):
            return False
        if not all(
            isinstance(evidence.get(k), str) and evidence[k].strip()
            for k in ("source", "statement", "validated_at")
        ):
            return False
        try:
            checked = _date(evidence["validated_at"])
            if checked > self.today or (
                ttl is not None and self.today >= checked + timedelta(days=ttl)
            ):
                return False
            if (
                evidence.get("evidence_date") is not None
                and _date(evidence["evidence_date"]) > checked
            ):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        return True

    def resolve_identity(self, name, identifiers, corroboration):
        """Resolve corroborated person identifiers; queue conflicts without merging."""
        payload = {"name": name, "identifiers": identifiers}
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(identifiers, list)
            or not identifiers
            or not all(isinstance(i, dict) for i in identifiers)
            or not self._support(corroboration, self.policy["refresh_days"]["identity"])
        ):
            return self._review(
                "identity_review_needed",
                "Missing corroborated identifiers or current identity evidence",
                payload,
            )
        try:
            normalized = set()
            for item in identifiers:
                if (
                    not isinstance(item.get("namespace"), str)
                    or item["namespace"] not in {"orcid", "openalex", "semantic_scholar"}
                    or item.get("verified") is not True
                    or not _text(item.get("source"))
                ):
                    raise ValueError("Every supplied identifier needs source-backed verification")
                normalized.add(
                    (item["namespace"], normalize_identifier(item["namespace"], item["value"]))
                )
            if len({namespace for namespace, _ in normalized}) != len(normalized):
                raise ValueError("Conflicting identifiers in one namespace")
        except (KeyError, TypeError, ValueError) as exc:
            return self._review("identity_review_needed", str(exc), payload)
        with self._transaction():
            owners = {
                row[0]
                for namespace, value in normalized
                for row in self.db.execute(
                    "SELECT owner FROM expert_ids WHERE namespace=? AND value=?", (namespace, value)
                )
            }
            if len(owners) > 1:
                return self._review(
                    "identity_review_needed",
                    "Identifiers point to different people; no merge performed",
                    payload,
                )
            owner = next(iter(owners), None)
            if owner:
                known = dict(
                    self.db.execute(
                        "SELECT namespace,value FROM expert_ids WHERE owner=?", (owner,)
                    ).fetchall()
                )
                if any(
                    namespace in known and known[namespace] != value
                    for namespace, value in normalized
                ):
                    return self._review(
                        "identity_review_needed",
                        "New identifier conflicts with this person's stored identity",
                        payload,
                    )
                status = "matched"
            else:
                # A shared name is a review trigger, never a merge key. Two separately
                # corroborated, distinct ORCIDs can safely remain distinct records.
                orcid = dict(normalized).get("orcid")
                for peer in self.db.execute(
                    "SELECT id FROM experts WHERE name_key=?", (_name_key(name),)
                ).fetchall():
                    other = self.db.execute(
                        "SELECT value FROM expert_ids WHERE owner=? AND namespace='orcid'",
                        (peer[0],),
                    ).fetchone()
                    if not orcid or not other or other[0] == orcid:
                        return self._review(
                            "identity_review_needed",
                            "Possible existing person with unlinked identifiers; review required",
                            payload,
                        )
                owner = "expert_" + uuid.uuid4().hex
                self.db.execute(
                    "INSERT INTO experts VALUES(?,?,?)", (owner, name.strip(), _name_key(name))
                )
                status = "created"
            for namespace, value in normalized:
                self.db.execute(
                    "INSERT OR IGNORE INTO expert_ids VALUES(?,?,?,?)",
                    (
                        namespace,
                        value,
                        owner,
                        _json({"identifiers": identifiers, "corroboration": corroboration}),
                    ),
                )
            return {"status": status, "expert_id": owner}

    def link_paper(self, expert_id, identifiers, version, scope_status, evidence):
        """Record one supported expert/publication/version link, or return a blocker."""
        payload = {"expert_id": expert_id, "identifiers": identifiers, "version": version}
        if scope_status == "out_of_scope":
            return {"status": "out_of_scope"}
        if scope_status != "in_scope":
            return self._review(
                "scope_review_needed", "Medical-neurology scope is not established", payload
            )
        if not _text(expert_id):
            return self._review(
                "paper_review_needed", "Expert identity must be resolved first", payload
            )
        if not self._support(evidence):
            return self._review(
                "evidence_review_needed",
                "A source and supporting scope/authorship statement are required",
                payload,
            )
        if (
            not isinstance(version, str)
            or not version.strip()
            or version.strip().casefold() in {"unknown", "null", "none"}
        ):
            return self._review(
                "paper_review_needed", "Paper version is unknown; do not invent v1", payload
            )
        if not isinstance(identifiers, list) or not all(isinstance(i, dict) for i in identifiers):
            return self._review(
                "paper_review_needed", "Paper identifiers must be structured records", payload
            )
        try:
            ids = {
                (x["namespace"], normalize_identifier(x["namespace"], x["value"]))
                for x in identifiers
                if isinstance(x.get("namespace"), str) and x["namespace"] in {"doi", "pmid"}
            }
            if not ids or len(ids) != len({n for n, _ in ids}) or len(identifiers) != len(ids):
                raise ValueError("Missing, duplicate, conflicting or unsupported paper identifiers")
        except (KeyError, ValueError, TypeError) as exc:
            return self._review("paper_review_needed", str(exc), payload)
        with self._transaction():
            if not self.db.execute("SELECT 1 FROM experts WHERE id=?", (expert_id,)).fetchone():
                return self._review(
                    "paper_review_needed", "Expert identity must be resolved first", payload
                )
            owners = {
                row[0]
                for n, v in ids
                for row in self.db.execute(
                    "SELECT owner FROM paper_ids WHERE namespace=? AND value=?", (n, v)
                )
            }
            if len(owners) > 1:
                return self._review(
                    "paper_review_needed", "Paper aliases point to different publications", payload
                )
            paper_id = next(iter(owners), None)
            if paper_id:
                known = dict(
                    self.db.execute(
                        "SELECT namespace,value FROM paper_ids WHERE owner=?", (paper_id,)
                    ).fetchall()
                )
                if any(n in known and known[n] != v for n, v in ids):
                    return self._review(
                        "paper_review_needed", "Conflicting alias for an existing paper", payload
                    )
            else:
                paper_id = "paper_" + uuid.uuid4().hex
                self.db.execute("INSERT INTO papers VALUES(?)", (paper_id,))
            for n, v in ids:
                self.db.execute("INSERT OR IGNORE INTO paper_ids VALUES(?,?,?)", (n, v, paper_id))
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO links VALUES(?,?,?,?)",
                (expert_id, paper_id, version.strip(), _json(evidence)),
            )
            return {
                "status": "linked" if cursor.rowcount else "unchanged",
                "expert_id": expert_id,
                "paper_id": paper_id,
                "version": version.strip(),
            }

    def put_evidence(self, expert_id, field, value, evidence, context="medical-neurology"):
        """Append accepted evidence while preserving newer or conflicting known facts."""
        payload = {
            "expert_id": expert_id,
            "field": field,
            "context": context,
            "proposed_value": value,
            "proposed_evidence": evidence,
        }
        if (
            not _text(expert_id)
            or not isinstance(field, str)
            or field not in FIELDS
            or not _text(context)
            or not isinstance(value, dict)
        ):
            return self._review(
                "evidence_review_needed", "Unknown field, context or value format", payload
            )
        if value.get("status") is not None and not isinstance(value["status"], str):
            return self._review("evidence_review_needed", "Evidence status must be text", payload)
        with self._transaction():
            if not self.db.execute("SELECT 1 FROM experts WHERE id=?", (expert_id,)).fetchone():
                return self._review("evidence_review_needed", "Unresolved expert", payload)
            previous = self.db.execute(
                "SELECT * FROM evidence_history WHERE expert_id=? AND field=? AND context=? ORDER BY id DESC LIMIT 1",
                (expert_id, field, context),
            ).fetchone()
            unknown = value.get("status") in {"unknown", "needs_reconfirmation"} or not any(
                v is not None and v != "" for v in value.values()
            )
            if unknown:
                return {
                    "status": "preserved",
                    "reason": "Unknown values never replace existing evidence",
                }
            if field == "current_affiliation" and not _text(value.get("institution")):
                return self._review(
                    "evidence_review_needed", "A nonempty institution is required", payload
                )
            if field == "professional_contact":
                contact_keys = {"email", "address", "contact_page_url", "url", "phone"}
                supplied = [
                    value[key] for key in contact_keys if key in value and value[key] is not None
                ]
                if not supplied or not all(_text(item) for item in supplied):
                    return self._review(
                        "evidence_review_needed",
                        "A nonempty professional address or contact page is required",
                        payload,
                    )
            if not self._support(evidence):
                return self._review(
                    "evidence_review_needed",
                    "Missing, future-dated, or invalid source evidence",
                    payload,
                )
            if field in {"current_affiliation", "professional_contact"}:
                current_sources = {
                    "institutional_profile",
                    "author_profile",
                    "expert_reply",
                    "recruiter_confirmed_note",
                }
                if (
                    not isinstance(evidence.get("source_kind"), str)
                    or evidence["source_kind"] not in current_sources
                    or evidence.get("claim_scope") != "current"
                ):
                    return self._review(
                        "evidence_review_needed",
                        "Current facts require a current professional source; historical publication metadata is insufficient",
                        payload,
                    )
            effective = evidence["validated_at"]
            if field == "public_openness_signal":
                if value.get("status") not in {
                    "explicit_offer",
                    "documented_activity_only",
                    "none_found",
                    "unclear",
                }:
                    return self._review(
                        "evidence_review_needed", "Invalid public-signal status", payload
                    )
                if value.get("status") == "explicit_offer" and (
                    not isinstance(value.get("offer_scope"), str)
                    or value["offer_scope"] not in {"individual", "lab_or_organization"}
                ):
                    return self._review(
                        "evidence_review_needed",
                        "An explicit invitation must identify individual or lab/organization scope",
                        payload,
                    )
            if field in PROTECTED:
                allowed = (
                    {"interested", "conditional", "declined"}
                    if field == "afterquery_interest"
                    else {"available", "unavailable"}
                )
                kinds = {"expert_reply", "recruiter_confirmed_note"} | (
                    {"expert_application"} if field == "afterquery_interest" else set()
                )
                if (
                    value.get("status") not in allowed
                    or not isinstance(evidence.get("source_kind"), str)
                    or evidence["source_kind"] not in kinds
                    or not isinstance(evidence.get("organization"), str)
                    or evidence["organization"].casefold() != "afterquery"
                    or evidence.get("subject_id") != expert_id
                    or not evidence.get("evidence_date")
                ):
                    return self._review(
                        "evidence_review_needed",
                        "Dated, attributable AfterQuery-specific confirmation required",
                        payload,
                    )
                effective = evidence["evidence_date"]
                if value.get("status") == "conditional" and not _conditions(
                    value.get("conditions")
                ):
                    return self._review(
                        "evidence_review_needed",
                        "Preserve the conditions attached to interest",
                        payload,
                    )
                if field == "availability" and value.get("hours_per_week") is not None:
                    hours = value["hours_per_week"]
                    if (
                        isinstance(hours, bool)
                        or not isinstance(hours, (int, float))
                        or not 0 <= hours <= 168
                    ):
                        return self._review(
                            "evidence_review_needed", "Invalid stated weekly capacity", payload
                        )
            if value.get("valid_until") is not None:
                try:
                    if _date(value["valid_until"]) < _date(effective):
                        raise ValueError("Validity precedes evidence")
                except (ValueError, TypeError):
                    return self._review(
                        "evidence_review_needed", "Invalid validity period", payload
                    )
            if previous:
                old_evidence = json.loads(previous["evidence"])
                if field not in PROTECTED:
                    prior_date, new_date = (
                        old_evidence.get("evidence_date"),
                        evidence.get("evidence_date"),
                    )
                    if prior_date and (not new_date or new_date < prior_date):
                        return self._review(
                            "evidence_review_needed",
                            "Older or undated source evidence cannot replace newer dated evidence",
                            payload,
                        )
                if effective < previous["effective_date"]:
                    return {
                        "status": "preserved",
                        "reason": "Older evidence cannot overwrite newer evidence",
                    }
                if effective == previous["effective_date"] and _json(value) != previous["value"]:
                    return self._review(
                        "evidence_review_needed",
                        "Conflicting evidence on the same date requires review",
                        payload,
                    )
            self.db.execute(
                "INSERT INTO evidence_history(expert_id,field,context,policy,value,evidence,validated_at,effective_date) VALUES(?,?,?,?,?,?,?,?)",
                (
                    expert_id,
                    field,
                    context,
                    self.policy_key,
                    _json(value),
                    _json(evidence),
                    evidence["validated_at"],
                    effective,
                ),
            )
            return {"status": "stored"}

    def get_evidence(self, expert_id, field, context="medical-neurology"):
        """Read the latest evidence and its freshness without renewing its dates."""
        if (
            not _text(expert_id)
            or not isinstance(field, str)
            or field not in FIELDS
            or not _text(context)
        ):
            raise ValueError("Known evidence field, expert and context required")
        row = self.db.execute(
            "SELECT * FROM evidence_history WHERE expert_id=? AND field=? AND context=? ORDER BY id DESC LIMIT 1",
            (expert_id, field, context),
        ).fetchone()
        if not row:
            return {"status": "missing", "value": None, "evidence": None, "next_check": None}
        value, evidence = json.loads(row["value"]), json.loads(row["evidence"])
        due = _date(row["effective_date"]) + timedelta(days=self.policy["refresh_days"][field])
        if value.get("valid_until"):
            due = min(due, _date(value["valid_until"]))
        future = (
            _date(row["effective_date"]) > self.today or _date(row["validated_at"]) > self.today
        )
        stale = future or self.today >= due or row["policy"] != self.policy_key
        # Reading cache never renews timestamps. Stale declines stay in the value;
        # callers must not interpret needs_reconfirmation as permission to contact.
        status = ("needs_reconfirmation" if field in PROTECTED else "stale") if stale else "fresh"
        result = {
            "status": status,
            "value": value,
            "evidence": evidence,
            "next_check": due.isoformat(),
        }
        if future:
            result["reason"] = "future_cached_evidence_date"
        return result

    def start_run(self, run_id):
        """Create or resume a logical run; reject policy changes for an existing run."""
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("Run ID required")
        with self._transaction():
            previous = self.db.execute("SELECT policy FROM runs WHERE id=?", (run_id,)).fetchone()
            if previous and previous[0] != _json(self.policy):
                raise ValueError("An existing run cannot reset its limits by changing policy")
            self.db.execute("INSERT OR IGNORE INTO runs VALUES(?,?)", (run_id, _json(self.policy)))

    def reserve_request(self, run_id, task_id, expert_id, quoted_cost_units=None):
        """Reserve before any source/model call, including preidentity work.

        expert_id can also be a stable source-qualified paper:... or candidate:...
        key. These are work subjects, never canonical person IDs or merge keys.
        """
        payload = {"run_id": run_id, "task_id": task_id, "expert_id": expert_id}
        if not all(_text(value) for value in (run_id, task_id, expert_id)):
            return self._review(
                "review_needed", "Run, task and work subject must be nonempty text", payload
            )
        with self._transaction():
            run = self.db.execute("SELECT policy FROM runs WHERE id=?", (run_id,)).fetchone()
            preidentity = isinstance(expert_id, str) and bool(
                re.fullmatch(r"(?:paper|candidate):\S+", expert_id)
            )
            resolved = (
                isinstance(expert_id, str)
                and self.db.execute("SELECT 1 FROM experts WHERE id=?", (expert_id,)).fetchone()
            )
            if (
                not run
                or not isinstance(task_id, str)
                or not task_id.strip()
                or not (preidentity or resolved)
            ):
                return self._review(
                    "review_needed",
                    "Known run, task and resolved expert or source-qualified work subject required",
                    payload,
                )
            budget = json.loads(run[0])["budgets"]
            previous = self.db.execute(
                "SELECT * FROM requests WHERE run_id=? AND task_id=? ORDER BY attempt DESC LIMIT 1",
                (run_id, task_id),
            ).fetchone()
            if previous:
                if previous["expert_id"] != expert_id:
                    return self._review(
                        "review_needed", "Task ID reused for a different expert", payload
                    )
                if previous["status"] == "completed":
                    return {
                        "status": "already_completed",
                        "result": json.loads(previous["result"]) if previous["result"] else None,
                    }
                if previous["status"] == "reserved":
                    return {
                        "status": "in_progress",
                        "reservation_id": previous["id"],
                        "reason": "Unknown outcome; no automatic replay after restart",
                    }
            attempt = previous["attempt"] + 1 if previous else 1
            rows = self.db.execute(
                "SELECT expert_id,cost FROM requests WHERE run_id=?", (run_id,)
            ).fetchall()
            try:
                cost = self._cost(quoted_cost_units) if quoted_cost_units is not None else None
            except ValueError:
                return self._review("deferred", "Invalid cost estimate", payload)
            cap = budget["max_cost_units_per_run"]
            reasons = []
            if cap is not None and cost is None:
                reasons.append("Unknown pricing cannot be treated as free")
            if len(rows) >= budget["max_requests_per_run"]:
                reasons.append("Run request limit reached")
            if sum(r["expert_id"] == expert_id for r in rows) >= budget["max_requests_per_expert"]:
                reasons.append("Expert request limit reached")
            if attempt > budget["max_attempts_per_task"]:
                reasons.append("Retry limit reached")
            known = {r["expert_id"] for r in rows if r["expert_id"].startswith("expert_")}
            if (
                resolved
                and expert_id not in known
                and len(known) >= budget["max_unique_experts_per_run"]
            ):
                reasons.append("Unique-expert research limit reached")
            spent = sum((Decimal(r["cost"]) for r in rows if r["cost"] is not None), Decimal(0))
            if cap is not None and cost is not None and spent + cost > self._cost(cap):
                reasons.append("Run cost-unit limit reached")
            if reasons:
                return self._review("deferred", "; ".join(reasons), payload)
            reservation = "request_" + uuid.uuid4().hex
            self.db.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?,?,?,?)",
                (
                    reservation,
                    run_id,
                    task_id,
                    expert_id,
                    attempt,
                    "reserved",
                    str(cost) if cost is not None else None,
                    None,
                ),
            )
            return {"status": "reserved", "reservation_id": reservation, "attempt": attempt}

    def reserve_field_research(
        self, run_id, expert_id, field, context="medical-neurology", quoted_cost_units=None
    ):
        """Mandatory enrichment entry point: reuse fresh evidence across papers."""
        if (
            not all(_text(value) for value in (run_id, expert_id, field, context))
            or field not in FIELDS
        ):
            return self._review(
                "review_needed",
                "Known field, run, expert and context required",
                {"run_id": run_id, "expert_id": expert_id, "field": field, "context": context},
            )
        cached = self.get_evidence(expert_id, field, context)
        if cached.get("reason") == "future_cached_evidence_date":
            return self._review(
                "review_needed",
                "Cached evidence has a future date; reconcile the checkpoint before research",
                {"expert_id": expert_id, "field": field, "context": context, "previous": cached},
            )
        if cached["status"] == "fresh":
            return {
                "status": "cached",
                **{k: cached[k] for k in ("value", "evidence", "next_check")},
            }
        if field in PROTECTED:
            return self._review(
                "review_needed",
                "Explicit confirmation needed; public research cannot establish interest or availability",
                {"expert_id": expert_id, "field": field, "context": context, "previous": cached},
            )
        task = hashlib.sha256(
            _json([expert_id, field, context, self.policy_key, cached["next_check"]]).encode()
        ).hexdigest()
        return self.reserve_request(run_id, "field:" + task, expert_id, quoted_cost_units)

    def finish_request(self, reservation_id, outcome, result=None):
        """Persist a reserved attempt's outcome; completed outcomes are immutable."""
        if (
            not _text(reservation_id)
            or not isinstance(outcome, str)
            or outcome not in {"completed", "failed"}
        ):
            raise ValueError("Outcome must be completed or failed")
        encoded = _json(result)
        with self._transaction():
            row = self.db.execute(
                "SELECT status,result FROM requests WHERE id=?", (reservation_id,)
            ).fetchone()
            if not row:
                raise ValueError("Unknown reservation")
            if row["status"] != "reserved":
                if row["status"] == outcome and row["result"] == encoded:
                    return {"status": outcome}
                raise ValueError("A finished request cannot be rewritten")
            self.db.execute(
                "UPDATE requests SET status=?,result=? WHERE id=?",
                (outcome, encoded, reservation_id),
            )
        return {"status": outcome}

    def counts(self):
        return {
            table: self.db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
            for table in (
                "experts",
                "papers",
                "links",
                "evidence_history",
                "requests",
                "review_queue",
            )
        }
