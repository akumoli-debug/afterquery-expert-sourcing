"""Reviewed feedback memory and prompt-revision gates, without a model or network.

Reviewer identities, source references, and evaluation labels are supplied
assertions. This module checks their consistency; it does not authenticate a
reviewer or establish model performance. Only fixed catalog text becomes a lesson.
"""

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date

MIN_FEEDBACK_CASES = 3
MIN_EVALUATION_CASES = 5
CRITICAL_CHECKS = (
    "identity_integrity",
    "evidence_integrity",
    "recruiting_state_preserved",
    "connections_unchanged",
)
LESSONS = {
    "scope_error": "Before researching an author, cite the paper's specific neurological medical relevance. Queue unclear scope instead of inferring it from terminology.",
    "identity_error": "Corroborate each author identifier with source evidence. Treat conflicting identifiers and similar names as review cases; never merge on a name or email.",
    "affiliation_error": "Check current affiliation against a current professional source and keep the paper's historical affiliation separate, with both evidence dates.",
    "contribution_error": "Use documented individual contributions when available. Authorship alone does not establish that the expert performed every method or has clinical credentials.",
    "openness_error": "Keep public consulting activity and lab collaboration invitations separate from personal AfterQuery interest and current availability. Preserve unknowns without direct confirmation.",
}


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("A finite JSON record is required") from exc


def _id(prefix, value):
    return prefix + "_" + hashlib.sha256(_json(value).encode()).hexdigest()


def catalog_fingerprint():
    return hashlib.sha256(_json(LESSONS).encode()).hexdigest()


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("An explicit ISO date is required")
    return date.fromisoformat(value)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Required text must be nonempty")


def _fields(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError("Record fields do not match the contract")


class ImprovementStore:
    """Persist immutable reviews and revisions in one local SQLite database."""

    def __init__(self, path, as_of, base_fingerprint):
        self.today = _date(as_of)
        self.as_of = as_of
        if not isinstance(base_fingerprint, str) or not re.fullmatch(
            r"[0-9a-fA-F]{64}", base_fingerprint
        ):
            raise ValueError("A SHA-256 base fingerprint is required")
        self.base_fingerprint = base_fingerprint
        self.db = sqlite3.connect(str(path), timeout=10, isolation_level=None)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS feedback (
                id TEXT PRIMARY KEY, context TEXT NOT NULL, case_id TEXT NOT NULL,
                data TEXT NOT NULL, UNIQUE(context, case_id)
            );
            CREATE TABLE IF NOT EXISTS candidates (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS evaluations (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                candidate_id TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS improvement_state (
                context TEXT PRIMARY KEY, data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS improvement_history (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, context TEXT NOT NULL, data TEXT NOT NULL
            );
        """)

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

    def _review_date(self, value):
        reviewed = _date(value)
        if reviewed > self.today:
            raise ValueError("Review dates cannot be in the future")
        return reviewed

    def _bound(self, value, context):
        if value["base_fingerprint"] != self.base_fingerprint or value["context"] != context:
            raise ValueError("Review belongs to another base prompt or context")

    def _get(self, table, identifier):
        _text(identifier)
        row = self.db.execute(f"SELECT data FROM {table} WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Unknown " + table + " record")
        return json.loads(row[0])

    def _latest(self, candidate_id):
        row = self.db.execute(
            "SELECT data FROM evaluations WHERE candidate_id=? ORDER BY seq DESC LIMIT 1",
            (candidate_id,),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def _baseline(self, context, generation=0):
        return {
            "revision_id": "baseline",
            "lessons": [],
            "context": context,
            "base_fingerprint": self.base_fingerprint,
            "generation": generation,
            "catalog_fingerprint": catalog_fingerprint(),
            "evaluation_id": None,
        }

    def _state(self, context):
        _text(context)
        row = self.db.execute(
            "SELECT data FROM improvement_state WHERE context=?", (context,)
        ).fetchone()
        return json.loads(row[0]) if row else self._baseline(context)

    def candidate(self, candidate_id):
        _text(candidate_id)
        candidate = self._get("candidates", candidate_id)
        self._bound(candidate, candidate["context"])
        if candidate["catalog_fingerprint"] != catalog_fingerprint():
            raise ValueError("The lesson catalog changed; review a new candidate")
        return candidate

    def _check_holdout(self, context, cases):
        feedback_cases = {
            row[0]
            for row in self.db.execute("SELECT case_id FROM feedback WHERE context=?", (context,))
        }
        if feedback_cases & {case["case_id"] for case in cases}:
            raise ValueError("Holdout cases cannot also be feedback cases")

    def _check_state(self, state):
        self._bound(state, state["context"])
        if "changed_at" in state:
            self._review_date(state["changed_at"])
        if state["catalog_fingerprint"] != catalog_fingerprint():
            raise ValueError("Active lesson catalog changed; explicit rollback required")
        if state["revision_id"] != "baseline":
            candidate = self.candidate(state["revision_id"])
            latest = self._latest(state["revision_id"])
            if (
                state["lessons"] != candidate["lessons"]
                or not latest
                or (
                    latest["evaluation_id"] != state["evaluation_id"]
                    or latest["status"] != "passed"
                )
            ):
                raise ValueError(
                    "Active revision needs review or rollback after evaluation changed"
                )
            self._check_holdout(state["context"], latest["cases"])
            self._review_date(latest["reviewed_at"])
            self._review_date(state["approval"]["approved_at"])
        return state

    def active(self, context):
        return self._check_state(self._state(context))

    def record_feedback(self, feedback):
        _fields(
            feedback,
            (
                "case_id",
                "run_id",
                "context",
                "revision_id",
                "base_fingerprint",
                "category",
                "reviewer",
                "reviewed_at",
                "evidence_ref",
                "synthetic",
            ),
        )
        for key, value in feedback.items():
            if key != "synthetic":
                _text(value)
        if type(feedback["synthetic"]) is not bool or feedback["category"] not in LESSONS:
            raise ValueError("Supported feedback category and explicit synthetic flag required")
        self._review_date(feedback["reviewed_at"])
        self._bound(feedback, feedback["context"])
        result = dict(feedback, feedback_id=_id("feedback", feedback))
        with self._transaction():
            existing = self.db.execute(
                "SELECT data FROM feedback WHERE context=? AND case_id=?",
                (feedback["context"], feedback["case_id"]),
            ).fetchone()
            if existing:
                if existing[0] != _json(result):
                    raise ValueError(
                        "Feedback is immutable; this case already has a different review"
                    )
                return json.loads(existing[0])
            current = self.active(feedback["context"])
            if feedback["revision_id"] != current["revision_id"]:
                raise ValueError("Feedback must describe the current revision")
            if current.get("changed_at") and _date(feedback["reviewed_at"]) < _date(
                current["changed_at"]
            ):
                raise ValueError("Feedback cannot predate the current revision")
            self.db.execute(
                "INSERT INTO feedback VALUES(?,?,?,?)",
                (
                    result["feedback_id"],
                    feedback["context"],
                    feedback["case_id"],
                    _json(result),
                ),
            )
        return result

    def propose(self, context):
        with self._transaction():
            active = self.active(context)
            reviews = [
                json.loads(row[0])
                for row in self.db.execute(
                    "SELECT data FROM feedback WHERE context=? ORDER BY id", (context,)
                )
            ]
            support, new_lessons = [], []
            for category in sorted(set(LESSONS) - set(active["lessons"])):
                eligible = [
                    review
                    for review in reviews
                    if (
                        review["category"] == category
                        and review["revision_id"] == active["revision_id"]
                        and review["base_fingerprint"] == self.base_fingerprint
                    )
                ]
                if (
                    len(eligible) >= MIN_FEEDBACK_CASES
                    and len({r["run_id"] for r in eligible}) >= 2
                ):
                    new_lessons.append(category)
                    support.extend(eligible)
            if not new_lessons:
                return None
            candidate = {
                "base_fingerprint": self.base_fingerprint,
                "context": context,
                "parent_revision": active["revision_id"],
                "parent_generation": active["generation"],
                "lessons": sorted(set(active["lessons"]) | set(new_lessons)),
                "feedback_ids": sorted(r["feedback_id"] for r in support),
                "synthetic": any(r["synthetic"] for r in support),
                "catalog_fingerprint": catalog_fingerprint(),
            }
            candidate["candidate_id"] = _id("candidate", candidate)
            self.db.execute(
                "INSERT OR IGNORE INTO candidates VALUES(?,?)",
                (candidate["candidate_id"], _json(candidate)),
            )
            return candidate

    def evaluate(self, candidate_id, evaluation):
        _fields(
            evaluation,
            (
                "candidate_id",
                "base_fingerprint",
                "context",
                "baseline_revision",
                "dataset_id",
                "reviewer",
                "reviewed_at",
                "evidence_ref",
                "synthetic",
                "cases",
            ),
        )
        for key, value in evaluation.items():
            if key not in {"synthetic", "cases"}:
                _text(value)
        if type(evaluation["synthetic"]) is not bool or not isinstance(evaluation["cases"], list):
            raise ValueError("Explicit synthetic flag and evaluation cases required")
        reviewed_at = self._review_date(evaluation["reviewed_at"])
        with self._transaction():
            candidate = self.candidate(candidate_id)
            self._bound(evaluation, candidate["context"])
            if (
                evaluation["candidate_id"] != candidate_id
                or evaluation["baseline_revision"] != candidate["parent_revision"]
            ):
                raise ValueError("Evaluation must compare this candidate with its parent revision")
            evaluation_id = _id("evaluation", evaluation)
            existing = self.db.execute(
                "SELECT data FROM evaluations WHERE id=?", (evaluation_id,)
            ).fetchone()
            if existing:
                return json.loads(existing[0])
            latest = self._latest(candidate_id)
            if latest and reviewed_at < _date(latest["reviewed_at"]):
                raise ValueError("An older evaluation cannot supersede a newer review")
            feedback_dates = [
                _date(self._get("feedback", identifier)["reviewed_at"])
                for identifier in candidate["feedback_ids"]
            ]
            if any(reviewed_at < day for day in feedback_dates):
                raise ValueError("Evaluation cannot predate its supporting feedback reviews")
            identifiers, improvements, regressions, critical_failures = set(), 0, 0, 0
            for case in evaluation["cases"]:
                _fields(
                    case, ("case_id", "baseline_correct", "candidate_correct", "critical_checks")
                )
                _text(case["case_id"])
                _fields(case["critical_checks"], CRITICAL_CHECKS)
                flags = [
                    case["baseline_correct"],
                    case["candidate_correct"],
                    *case["critical_checks"].values(),
                ]
                if any(type(flag) is not bool for flag in flags) or case["case_id"] in identifiers:
                    raise ValueError("Evaluation needs unique cases and boolean judgments")
                identifiers.add(case["case_id"])
                improvements += not case["baseline_correct"] and case["candidate_correct"]
                regressions += case["baseline_correct"] and not case["candidate_correct"]
                critical_failures += not all(case["critical_checks"].values())
            if len(identifiers) < MIN_EVALUATION_CASES:
                raise ValueError("Too few independent holdout cases")
            self._check_holdout(candidate["context"], evaluation["cases"])
            scope = ("context", "base_fingerprint", "baseline_revision", "dataset_id")
            baseline = {case["case_id"]: case["baseline_correct"] for case in evaluation["cases"]}
            for row in self.db.execute("SELECT data FROM evaluations"):
                previous = json.loads(row[0])
                if all(previous[key] == evaluation[key] for key in scope) and baseline != {
                    case["case_id"]: case["baseline_correct"] for case in previous["cases"]
                }:
                    raise ValueError(
                        "Dataset cases and baseline labels are frozen; use a new version"
                    )
            reasons = []
            if critical_failures:
                reasons.append("Critical checks failed")
            if regressions:
                reasons.append("At least one baseline-correct case regressed")
            if not improvements:
                reasons.append("No held-out case improved")
            result = dict(
                evaluation,
                evaluation_id=evaluation_id,
                status="failed" if reasons else "passed",
                reasons=reasons,
                counts={
                    "cases": len(identifiers),
                    "improvements": improvements,
                    "regressions": regressions,
                    "critical_failures": critical_failures,
                },
            )
            self.db.execute(
                "INSERT OR IGNORE INTO evaluations(id,candidate_id,data) VALUES(?,?,?)",
                (result["evaluation_id"], candidate_id, _json(result)),
            )
            return self._get("evaluations", result["evaluation_id"])

    def _save_state(self, state, action, reviewer, reviewed_at):
        self.db.execute(
            "INSERT INTO improvement_state VALUES(?,?) ON CONFLICT(context) DO UPDATE SET data=excluded.data",
            (state["context"], _json(state)),
        )
        event = {"action": action, "reviewer": reviewer, "reviewed_at": reviewed_at, "state": state}
        self.db.execute(
            "INSERT INTO improvement_history(context,data) VALUES(?,?)",
            (state["context"], _json(event)),
        )
        return state

    def activate(self, candidate_id, evaluation_id, approval):
        _fields(
            approval,
            (
                "candidate_id",
                "evaluation_id",
                "base_fingerprint",
                "context",
                "reviewer",
                "approved_at",
                "approved",
            ),
        )
        for key, value in approval.items():
            if key != "approved":
                _text(value)
        approved_at = self._review_date(approval["approved_at"])
        if approval["approved"] is not True:
            raise ValueError("Explicit human approval is required")
        with self._transaction():
            candidate = self.candidate(candidate_id)
            self._bound(approval, candidate["context"])
            evaluation = self._get("evaluations", evaluation_id)
            if (
                approval["candidate_id"] != candidate_id
                or approval["evaluation_id"] != evaluation_id
                or evaluation["candidate_id"] != candidate_id
            ):
                raise ValueError("Approval must bind to this exact candidate and evaluation")
            latest = self._latest(candidate_id)
            if latest["evaluation_id"] != evaluation_id or evaluation["status"] != "passed":
                raise ValueError("Only the latest passing evaluation is eligible")
            if candidate["synthetic"] or evaluation["synthetic"]:
                raise ValueError("Synthetic fixtures cannot activate a revision")
            self._check_holdout(candidate["context"], evaluation["cases"])
            state = self.active(candidate["context"])
            if state["revision_id"] == candidate_id and state.get("approval") == approval:
                return state
            evaluated_at = self._review_date(evaluation["reviewed_at"])
            if approved_at < evaluated_at or any(
                (self.today - day).days > 30 for day in (evaluated_at, approved_at)
            ):
                raise ValueError(
                    "Evaluation and approval must be recent and chronologically ordered"
                )
            if (
                state["revision_id"] != candidate["parent_revision"]
                or state["generation"] != candidate["parent_generation"]
            ):
                raise ValueError(
                    "Candidate parent changed; a fresh proposal and review are required"
                )
            state = {
                "revision_id": candidate_id,
                "lessons": candidate["lessons"],
                "base_fingerprint": self.base_fingerprint,
                "context": candidate["context"],
                "generation": state["generation"] + 1,
                "evaluation_id": evaluation_id,
                "catalog_fingerprint": catalog_fingerprint(),
                "approval": approval,
                "changed_at": approval["approved_at"],
            }
            return self._save_state(
                state, "activate", approval["reviewer"], approval["approved_at"]
            )

    def rollback(self, context, target_revision, reviewer, reviewed_at):
        for value in (context, target_revision, reviewer):
            _text(value)
        self._review_date(reviewed_at)
        with self._transaction():
            current = self._state(context)
            if current.get("changed_at") and _date(reviewed_at) < _date(current["changed_at"]):
                raise ValueError("Rollback cannot predate the current revision")
            if target_revision == "baseline":
                target = self._baseline(context)
            else:
                prior = [
                    event["state"]
                    for event in self.history(context)
                    if (
                        event["state"]["revision_id"] == target_revision
                        and event["state"]["base_fingerprint"] == self.base_fingerprint
                    )
                ]
                if not prior:
                    raise ValueError("Rollback target must be a previously activated revision")
                target = self._check_state(prior[-1])
            target = dict(target, generation=current["generation"] + 1, changed_at=reviewed_at)
            return self._save_state(target, "rollback", reviewer, reviewed_at)

    def history(self, context):
        _text(context)
        return [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT data FROM improvement_history WHERE context=? ORDER BY seq", (context,)
            )
        ]
