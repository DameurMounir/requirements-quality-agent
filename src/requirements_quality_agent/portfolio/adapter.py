"""Fail-closed adapter from an approved local review to RequirementsAssessment.v1."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from transformation_portfolio_contracts import (
    __version__ as contracts_version,
)
from transformation_portfolio_contracts import (
    artifact_digest,
    calculate_chain_sha256,
    decision_subject_digest,
    payload_digest,
    validate_document,
)
from transformation_portfolio_contracts.canonical import JSONValue

from requirements_quality_agent.adapters.input.local_pack import LoadedPack, load_case_pack
from requirements_quality_agent.controls.approval import review_artifact_digest
from requirements_quality_agent.domain.enums import (
    ApprovalAction,
    EvidenceVerdict,
    FindingStatus,
)
from requirements_quality_agent.domain.models import (
    ApprovalRecord,
    Requirement,
    ResolvedCitation,
    ReviewArtifact,
    VerifiedFinding,
)

CONTRACT_NAME = "RequirementsAssessment.v1"
CONTRACT_SCHEMA = (
    "https://raw.githubusercontent.com/DameurMounir/"
    "transformation-portfolio-contracts/v1.0.0/"
    "schemas/stages/requirements-assessment.v1.schema.json"
)
CONTRACT_VERSION = "1.0.0"
CONTRACT_RELEASE = "v1.0.0"
CONTRACT_COMMIT = "7362a85f381842d5178fc8b12bad48759fd46ec9"  # pragma: allowlist secret
CONTRACT_TREE = "194c5907711559ffeedc4fb11f104e92cabe132d"  # pragma: allowlist secret
CONTRACT_WHEEL_SHA256 = (
    "b4ccab6f65443bc29dcc065ddd6c74e2952ba7e8d1ab2c518433eec1c29853a9"  # pragma: allowlist secret
)
PRODUCER_REPOSITORY = "DameurMounir/requirements-quality-agent"
PRODUCER_RELEASE = "v0.2.0"
PRODUCER_VERSION = "0.2.0"
ZERO_SHA256 = "0" * 64
GIT_OBJECT = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


class PortfolioExportRejected(RuntimeError):
    """Raised when portable export cannot preserve every required binding."""


@dataclass(frozen=True, slots=True)
class PortfolioIdentity:
    transformation_id: str
    case_id: str
    local_case_id: str
    requirements_baseline_id: str


@dataclass(frozen=True, slots=True)
class PortfolioExportResult:
    path: Path
    artifact_id: str
    artifact_sha256: str
    payload_sha256: str
    chain_sha256: str
    raw_sha256: str


def _load_object(path: Path, *, label: str) -> dict[str, JSONValue]:
    if path.is_symlink() or not path.is_file():
        raise PortfolioExportRejected(f"{label} must be a regular file: {path}")

    def reject_duplicate_keys(
        pairs: list[tuple[str, JSONValue]],
    ) -> dict[str, JSONValue]:
        value: dict[str, JSONValue] = {}
        for key, item in pairs:
            if key in value:
                raise PortfolioExportRejected(f"{label} contains a duplicate JSON key: {key}")
            value[key] = item
        return value

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PortfolioExportRejected(f"{label} is not valid UTF-8 JSON: {path}") from exc
    if not isinstance(value, dict):
        raise PortfolioExportRejected(f"{label} must be a JSON object: {path}")
    return cast(dict[str, JSONValue], value)


def _load_identity(repository_root: Path, relative_path: Path) -> PortfolioIdentity:
    path = _safe_existing_file(repository_root, relative_path, label="identity map")
    raw = _load_object(path, label="identity map")
    expected_keys = {
        "schema_version",
        "canonical_transformation_id",
        "canonical_case_id",
        "local_case_id",
        "requirements_baseline_id",
        "relationship",
    }
    if set(raw) != expected_keys:
        raise PortfolioExportRejected("identity map fields do not match the v1 adapter contract")
    if raw.get("schema_version") != "1.0.0" or raw.get("relationship") != (
        "SAME_SYNTHETIC_TRANSFORMATION"
    ):
        raise PortfolioExportRejected("identity map version or relationship is unsupported")
    values = {
        key: raw.get(key)
        for key in (
            "canonical_transformation_id",
            "canonical_case_id",
            "local_case_id",
            "requirements_baseline_id",
        )
    }
    if not all(isinstance(value, str) and value for value in values.values()):
        raise PortfolioExportRejected("identity map contains an invalid canonical identity")
    return PortfolioIdentity(
        transformation_id=cast(str, values["canonical_transformation_id"]),
        case_id=cast(str, values["canonical_case_id"]),
        local_case_id=cast(str, values["local_case_id"]),
        requirements_baseline_id=cast(str, values["requirements_baseline_id"]),
    )


def _verify_contract_lock(repository_root: Path) -> None:
    path = _safe_existing_file(
        repository_root,
        Path("portfolio/contracts-lock.json"),
        label="contracts lock",
    )
    raw = _load_object(path, label="contracts lock")
    expected: dict[str, JSONValue] = {
        "schema_version": "1.0.0",
        "repository": "DameurMounir/transformation-portfolio-contracts",
        "release": CONTRACT_RELEASE,
        "source_commit_sha": CONTRACT_COMMIT,
        "source_tree_sha": CONTRACT_TREE,
        "wheel_sha256": CONTRACT_WHEEL_SHA256,
        "contract": CONTRACT_NAME,
        "contract_version": CONTRACT_VERSION,
        "producer_release": PRODUCER_RELEASE,
    }
    if raw != expected:
        raise PortfolioExportRejected("contracts lock does not match the compiled adapter pin")
    if contracts_version != CONTRACT_VERSION:
        raise PortfolioExportRejected(
            f"installed contracts version must be {CONTRACT_VERSION}, got {contracts_version}"
        )


def _safe_existing_file(repository_root: Path, relative_path: Path, *, label: str) -> Path:
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise PortfolioExportRejected(f"{label} path must be repository-relative")
    candidate = repository_root / relative_path
    current = repository_root
    for part in relative_path.parts:
        current /= part
        if current.is_symlink():
            raise PortfolioExportRejected(f"{label} path may not contain a symlink")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(repository_root)
    except (OSError, ValueError) as exc:
        raise PortfolioExportRejected(f"{label} must remain inside the repository") from exc
    return resolved


def _safe_output_file(repository_root: Path, relative_path: Path) -> Path:
    if relative_path.is_absolute() or ".." in relative_path.parts or not relative_path.name:
        raise PortfolioExportRejected("output path must be a repository-relative file")
    parent = repository_root / relative_path.parent
    current = repository_root
    for part in relative_path.parent.parts:
        current /= part
        if current.is_symlink():
            raise PortfolioExportRejected("output path may not contain a symlink")
    parent.mkdir(parents=True, exist_ok=True)
    try:
        resolved_parent = parent.resolve(strict=True)
        resolved_parent.relative_to(repository_root)
    except (OSError, ValueError) as exc:
        raise PortfolioExportRejected("output path must remain inside the repository") from exc
    target = resolved_parent / relative_path.name
    if target.exists() or target.is_symlink():
        raise PortfolioExportRejected("portable artifact output already exists")
    return target


def _utc_timestamp(value: datetime) -> str:
    normalized = value.astimezone(UTC)
    return normalized.isoformat(timespec="seconds").replace("+00:00", "Z")


def _source_paths(pack: LoadedPack) -> dict[str, str]:
    return {document.source_id: document.relative_path for document in pack.documents}


def _evidence_from_requirement(
    requirement: Requirement,
    source_paths: dict[str, str],
    *,
    evidence_id: str,
    verdict: str,
) -> dict[str, JSONValue]:
    span = requirement.source_span
    try:
        source_path = source_paths[span.source_id]
    except KeyError as exc:
        raise PortfolioExportRejected(f"source path is unavailable for {span.source_id}") from exc
    return {
        "evidence_id": evidence_id,
        "source_artifact_id": span.source_id,
        "source_id": span.source_id,
        "source_path": source_path,
        "source_sha256": span.source_sha256,
        "exact_quote": span.exact_text,
        "quote_sha256": span.exact_text_sha256,
        "location": {
            "start_character": span.char_start,
            "end_character": span.char_end,
        },
        "evidence_verdict": verdict,
    }


def _evidence_from_citation(
    citation: ResolvedCitation,
    source_paths: dict[str, str],
    *,
    evidence_id: str,
) -> dict[str, JSONValue] | None:
    if (
        citation.verdict is not EvidenceVerdict.RESOLVED
        or citation.source_sha256 is None
        or citation.quote_sha256 is None
        or citation.char_start is None
        or citation.char_end is None
    ):
        return None
    try:
        source_path = source_paths[citation.source_id]
    except KeyError as exc:
        raise PortfolioExportRejected(
            f"source path is unavailable for {citation.source_id}"
        ) from exc
    return {
        "evidence_id": evidence_id,
        "source_artifact_id": citation.source_id,
        "source_id": citation.source_id,
        "source_path": source_path,
        "source_sha256": citation.source_sha256,
        "exact_quote": citation.exact_quote,
        "quote_sha256": citation.quote_sha256,
        "location": {
            "start_character": citation.char_start,
            "end_character": citation.char_end,
        },
        "evidence_verdict": "SUPPORTS",
    }


def _finding_status(value: FindingStatus) -> str:
    return {
        FindingStatus.CANDIDATE: "OPEN",
        FindingStatus.VERIFIED: "OPEN",
        FindingStatus.NEEDS_REVIEW: "OPEN",
        FindingStatus.CONFIRMED: "ACKNOWLEDGED",
        FindingStatus.REJECTED: "CLOSED",
        FindingStatus.BLOCKED: "OPEN",
    }[value]


def _portable_finding(
    finding: VerifiedFinding,
    requirements: dict[str, Requirement],
    source_paths: dict[str, str],
) -> dict[str, JSONValue]:
    evidence: list[JSONValue] = []
    for index, citation in enumerate(finding.citations, 1):
        item = _evidence_from_citation(
            citation,
            source_paths,
            evidence_id=f"EVID-{finding.finding_id}-{index:02d}",
        )
        if item is not None:
            evidence.append(item)
    if not evidence:
        for index, requirement_id in enumerate(finding.requirement_ids, 1):
            try:
                requirement = requirements[requirement_id]
            except KeyError as exc:
                raise PortfolioExportRejected(
                    f"finding references unknown requirement {requirement_id}"
                ) from exc
            evidence.append(
                _evidence_from_requirement(
                    requirement,
                    source_paths,
                    evidence_id=f"EVID-{finding.finding_id}-{index:02d}",
                    verdict="INCONCLUSIVE",
                )
            )
    status = _finding_status(finding.status)
    required_actions: list[JSONValue] = []
    if status in {"OPEN", "ACKNOWLEDGED"}:
        description = finding.clarification_question or (
            f"Resolve {finding.finding_id} before treating the affected requirements as buildable."
        )
        required_actions.append(
            {
                "action_id": f"ACT-{finding.finding_id}",
                "description": description,
                "status": "OPEN",
            }
        )
    return {
        "finding_id": finding.finding_id,
        "finding_type": finding.issue_type.value,
        "severity": finding.severity.value,
        "status": status,
        "summary": finding.explanation,
        "reason_codes": [finding.issue_type.value],
        "evidence_refs": evidence,
        "owner": {"actor_id": "UNASSIGNED", "role": "REQUIREMENTS_OWNER"},
        "required_actions": required_actions,
    }


def _decision(
    approval: ApprovalRecord,
    *,
    subject_digest: str,
) -> dict[str, JSONValue]:
    rationale = approval.comment or (
        f"Confirmed by local approval {approval.approval_id} bound to review artifact "
        f"{approval.artifact_sha256}."
    )
    return {
        "decision_id": approval.approval_id,
        "actor_id": approval.reviewer_id,
        "role": "REQUIREMENTS_REVIEWER",
        "authority_scope": "REQUIREMENTS_BASELINE_REVIEW",
        "action": "CONFIRM",
        "outcome": "APPROVED",
        "rationale": rationale,
        "conditions": [],
        "artifact_digest": subject_digest,
        "recorded_at": _utc_timestamp(approval.decided_at),
        "review_round": approval.review_round,
    }


def _build_payload(
    review: ReviewArtifact,
    approval: ApprovalRecord,
    pack: LoadedPack,
    identity: PortfolioIdentity,
    *,
    subject_digest: str,
) -> dict[str, JSONValue]:
    requirements = {item.requirement_id: item for item in review.requirements}
    source_paths = _source_paths(pack)
    portable_findings = [
        _portable_finding(item, requirements, source_paths) for item in review.findings
    ]
    unresolved_ids = {
        requirement_id
        for finding in review.findings
        if _finding_status(finding.status) in {"OPEN", "ACKNOWLEDGED"}
        for requirement_id in finding.requirement_ids
    }
    portable_requirements: list[JSONValue] = []
    for requirement in review.requirements:
        portable_requirements.append(
            {
                "requirement_id": requirement.requirement_id,
                "statement": requirement.text,
                "status": (
                    "NEEDS_CLARIFICATION"
                    if requirement.requirement_id in unresolved_ids
                    else "CONFIRMED"
                ),
                "priority": "MUST",
                "evidence_refs": [
                    _evidence_from_requirement(
                        requirement,
                        source_paths,
                        evidence_id=f"EVID-{requirement.requirement_id}",
                        verdict="SUPPORTS",
                    )
                ],
            }
        )
    questions: list[JSONValue] = []
    for finding in sorted(review.findings, key=lambda item: item.finding_id):
        if finding.clarification_question is None:
            continue
        questions.append(
            {
                "question_id": f"QST-{finding.finding_id}",
                "requirement_ids": cast(JSONValue, sorted(finding.requirement_ids)),
                "question": finding.clarification_question,
                "owner": "UNASSIGNED",
            }
        )
    human_decision = _decision(approval, subject_digest=subject_digest)
    revisions: list[JSONValue] = [
        {
            "revision_id": item.proposal_id,
            "requirement_id": item.requirement_id,
            "original_sha256": item.original_text_sha256,
            "revised_statement": item.proposed_text,
            "approval": human_decision,
        }
        for item in review.revisions
    ]
    confirmed = len(review.requirements) - len(unresolved_ids)
    total = len(review.requirements)
    critical_unresolved = sum(
        item.get("severity") == "CRITICAL" and item.get("status") in {"OPEN", "ACKNOWLEDGED"}
        for item in portable_findings
    )
    return {
        "requirements_baseline_id": identity.requirements_baseline_id,
        "source_pack_sha256": review.source_pack_sha256,
        "requirements": portable_requirements,
        "findings": cast(JSONValue, portable_findings),
        "open_clarification_questions": questions,
        "approved_revisions": revisions,
        "critical_unresolved_count": critical_unresolved,
        "scorecard": {
            "total_requirements": total,
            "confirmed": confirmed,
            "unresolved": len(unresolved_ids),
            "rejected": 0,
            "quality_score_basis_points": (confirmed * 10000) // total,
        },
        "analysis_provenance": {
            "analysis_method": (
                f"requirements-quality-agent {review.provenance.adapter} adapter; "
                f"local workflow requirements-review/v1"
            ),
            "rulebook_sha256": review.provenance.prompt_sha256,
            "analysis_sha256": approval.artifact_sha256,
        },
        "human_review": human_decision,
    }


def build_requirements_assessment(
    *,
    repository_root: Path,
    review: ReviewArtifact,
    approval: ApprovalRecord,
    producer_commit: str,
    producer_tree: str,
    identity_map: Path = Path("portfolio/atlasbridge-id-map.json"),
    artifact_id: str | None = None,
) -> dict[str, JSONValue]:
    """Build and validate a portable artifact without writing it."""

    root = repository_root.resolve(strict=True)
    _verify_contract_lock(root)
    if not GIT_OBJECT.fullmatch(producer_commit) or not GIT_OBJECT.fullmatch(producer_tree):
        raise PortfolioExportRejected("producer commit and tree must be full lowercase Git SHAs")
    if approval.action is not ApprovalAction.APPROVE:
        raise PortfolioExportRejected("only an APPROVE decision permits portfolio export")
    if approval.run_id != review.run_id or approval.artifact_sha256 != review_artifact_digest(
        review
    ):
        raise PortfolioExportRejected("approval does not bind the current local review artifact")
    try:
        pack = load_case_pack(root)
    except Exception as exc:
        raise PortfolioExportRejected("source pack could not be loaded safely") from exc
    if pack.source_pack_sha256 != review.source_pack_sha256:
        raise PortfolioExportRejected("source pack changed after the approved review")
    if tuple(item.requirement_id for item in pack.requirements) != tuple(
        item.requirement_id for item in review.requirements
    ):
        raise PortfolioExportRejected("approved requirement identities differ from the source pack")
    identity = _load_identity(root, identity_map)
    if identity.local_case_id != pack.manifest.case_id:
        raise PortfolioExportRejected("identity map local_case_id contradicts the source manifest")
    resolved_artifact_id = artifact_id or f"RQA-{review.run_id}"
    placeholder_payload = _build_payload(
        review,
        approval,
        pack,
        identity,
        subject_digest=ZERO_SHA256,
    )
    placeholder_decision = cast(dict[str, JSONValue], placeholder_payload["human_review"])
    document: dict[str, JSONValue] = {
        "$schema": CONTRACT_SCHEMA,
        "spec_version": CONTRACT_VERSION,
        "digest_profile": "TPC-JCS-SHA256-v1",
        "artifact_type": "RequirementsAssessment",
        "artifact_id": resolved_artifact_id,
        "transformation_id": identity.transformation_id,
        "case_id": identity.case_id,
        "stage": "REQUIREMENTS_QUALITY",
        "status": "HUMAN_CONFIRMED",
        "produced_at": _utc_timestamp(approval.decided_at),
        "producer": {
            "repository": PRODUCER_REPOSITORY,
            "source_uri": f"https://github.com/{PRODUCER_REPOSITORY}",
            "release": PRODUCER_RELEASE,
            "commit_sha": producer_commit,
            "tree_sha": producer_tree,
            "tool_version": PRODUCER_VERSION,
        },
        "inputs": [],
        "authority": placeholder_decision,
        "payload_sha256": ZERO_SHA256,
        "artifact_sha256": ZERO_SHA256,
        "chain_sha256": ZERO_SHA256,
        "payload": placeholder_payload,
        "limitations": [
            (
                "Synthetic AtlasBridge case; no production, legal, regulatory, "
                "or universal fitness is claimed."
            ),
            (
                "The v0.1.0 local model has no MoSCoW field; MUST is a conservative "
                "adapter default, not a business-priority decision."
            ),
            (
                "Human confirmation validates the reviewed baseline and does not "
                "authorize implementation or release."
            ),
        ],
    }
    subject_digest = decision_subject_digest(document)
    if subject_digest is None:
        raise PortfolioExportRejected("contracts validator could not derive the decision subject")
    payload = _build_payload(
        review,
        approval,
        pack,
        identity,
        subject_digest=subject_digest,
    )
    document["payload"] = payload
    document["authority"] = cast(dict[str, JSONValue], payload["human_review"])
    document["payload_sha256"] = payload_digest(payload)
    document["artifact_sha256"] = artifact_digest(document)
    document["chain_sha256"] = calculate_chain_sha256(
        artifact_id=resolved_artifact_id,
        artifact_sha256=cast(str, document["artifact_sha256"]),
    )
    try:
        result = validate_document(document, contract=CONTRACT_NAME)
    except Exception as exc:
        raise PortfolioExportRejected("portable artifact failed contract validation") from exc
    if (
        result.artifact_id != resolved_artifact_id
        or result.artifact_sha256 != document["artifact_sha256"]
        or result.payload_sha256 != document["payload_sha256"]
    ):
        raise PortfolioExportRejected("contracts validation returned inconsistent digests")
    return document


def export_requirements_assessment(
    *,
    repository_root: Path,
    review: ReviewArtifact,
    approval: ApprovalRecord,
    output: Path,
    producer_commit: str,
    producer_tree: str,
    identity_map: Path = Path("portfolio/atlasbridge-id-map.json"),
    artifact_id: str | None = None,
) -> PortfolioExportResult:
    """Write one validated portable artifact without replacing an existing path."""

    root = repository_root.resolve(strict=True)
    document = build_requirements_assessment(
        repository_root=root,
        review=review,
        approval=approval,
        producer_commit=producer_commit,
        producer_tree=producer_tree,
        identity_map=identity_map,
        artifact_id=artifact_id,
    )
    target = _safe_output_file(root, output)
    raw = (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    staging = target.parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
    try:
        with staging.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staging, target)
    except FileExistsError as exc:
        raise PortfolioExportRejected("portable artifact output already exists") from exc
    except OSError as exc:
        raise PortfolioExportRejected(
            "portable artifact could not be committed atomically"
        ) from exc
    finally:
        with suppress(FileNotFoundError):
            staging.unlink()
    persisted = _load_object(target, label="persisted portable artifact")
    try:
        validated = validate_document(persisted, contract=CONTRACT_NAME)
    except Exception as exc:
        raise PortfolioExportRejected("persisted portable artifact failed read-back") from exc
    artifact_sha = cast(str, document["artifact_sha256"])
    payload_sha = cast(str, document["payload_sha256"])
    if validated.artifact_sha256 != artifact_sha or validated.payload_sha256 != payload_sha:
        raise PortfolioExportRejected("persisted portable artifact digest read-back failed")
    return PortfolioExportResult(
        path=target,
        artifact_id=cast(str, document["artifact_id"]),
        artifact_sha256=artifact_sha,
        payload_sha256=payload_sha,
        chain_sha256=cast(str, document["chain_sha256"]),
        raw_sha256=hashlib.sha256(raw).hexdigest(),
    )
