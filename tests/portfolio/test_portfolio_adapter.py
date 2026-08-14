from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from transformation_portfolio_contracts import (
    calculate_chain_sha256,
    decision_subject_digest,
    validate_document,
)

from requirements_quality_agent.adapters.storage.local_store import LocalRunStore
from requirements_quality_agent.application.services import ReviewService
from requirements_quality_agent.controls.approval import review_artifact_digest
from requirements_quality_agent.domain.enums import ApprovalAction, EvidenceVerdict
from requirements_quality_agent.domain.models import (
    ApprovalRecord,
    ApprovalSubmission,
    ReviewArtifact,
)
from requirements_quality_agent.portfolio.adapter import (
    PortfolioExportRejected,
    build_requirements_assessment,
    export_requirements_assessment,
)

COMMIT_SHA = "a" * 40
TREE_SHA = "b" * 40


def _approved_run(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
    *,
    run_id: str = "RUN-PORTFOLIO-001",
) -> tuple[ReviewArtifact, ApprovalRecord]:
    service = service_factory(reviewer_id="MOUNIR")
    result = service.analyze(run_id=run_id)
    service.decide(
        submission=submission_factory(
            result.request,
            ApprovalAction.APPROVE,
            comment="Approved for the synthetic portfolio demonstration.",
        ),
        output_root="output",
    )
    return LocalRunStore(
        repository_root=repository,
        state_root=Path("run-state"),
    ).load_approved(run_id)


def test_builds_valid_deterministic_requirements_assessment(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)

    first = build_requirements_assessment(
        repository_root=repository,
        review=review,
        approval=approval,
        producer_commit=COMMIT_SHA,
        producer_tree=TREE_SHA,
    )
    second = build_requirements_assessment(
        repository_root=repository,
        review=review,
        approval=approval,
        producer_commit=COMMIT_SHA,
        producer_tree=TREE_SHA,
    )

    assert first == second
    validated = validate_document(first, contract="RequirementsAssessment.v1")
    assert validated.artifact_sha256 == first["artifact_sha256"]
    assert first["authority"] == first["payload"]["human_review"]
    assert first["authority"]["artifact_digest"] == decision_subject_digest(first)
    assert first["producer"]["release"] == "v0.2.0"
    assert first["producer"]["commit_sha"] == COMMIT_SHA
    assert first["inputs"] == []
    assert len(first["payload"]["requirements"]) == 50
    assert {item["priority"] for item in first["payload"]["requirements"]} == {"MUST"}
    scorecard = first["payload"]["scorecard"]
    assert scorecard["confirmed"] + scorecard["unresolved"] == 50
    assert first["chain_sha256"] == calculate_chain_sha256(
        artifact_id=first["artifact_id"],
        artifact_sha256=first["artifact_sha256"],
    )


def test_export_is_write_once_and_read_back_verified(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)
    output = Path("artifacts/01-requirements-assessment.v1.json")

    result = export_requirements_assessment(
        repository_root=repository,
        review=review,
        approval=approval,
        output=output,
        producer_commit=COMMIT_SHA,
        producer_tree=TREE_SHA,
    )

    assert result.path == repository / output
    assert result.path.is_file()
    persisted = json.loads(result.path.read_text(encoding="utf-8"))
    assert persisted["artifact_sha256"] == result.artifact_sha256
    assert persisted["payload_sha256"] == result.payload_sha256
    assert persisted["chain_sha256"] == result.chain_sha256
    with pytest.raises(PortfolioExportRejected, match="already exists"):
        export_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            output=output,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )


def test_unresolved_citation_uses_inconclusive_requirement_evidence(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)
    first_finding = review.findings[0]
    unresolved = first_finding.citations[0].model_copy(
        update={
            "verdict": EvidenceVerdict.QUOTE_NOT_FOUND,
            "source_sha256": None,
            "char_start": None,
            "char_end": None,
            "quote_sha256": None,
        }
    )
    changed_finding = first_finding.model_copy(update={"citations": (unresolved,)})
    changed_review = review.model_copy(update={"findings": (changed_finding, *review.findings[1:])})
    changed_approval = approval.model_copy(
        update={"artifact_sha256": review_artifact_digest(changed_review)}
    )

    artifact = build_requirements_assessment(
        repository_root=repository,
        review=changed_review,
        approval=changed_approval,
        producer_commit=COMMIT_SHA,
        producer_tree=TREE_SHA,
    )

    evidence = artifact["payload"]["findings"][0]["evidence_refs"]
    assert evidence
    assert {item["evidence_verdict"] for item in evidence} == {"INCONCLUSIVE"}


@pytest.mark.parametrize(
    ("commit", "tree"),
    [("short", TREE_SHA), (COMMIT_SHA.upper(), TREE_SHA), (COMMIT_SHA, "0" * 39)],
)
def test_rejects_invalid_producer_identity(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
    commit: str,
    tree: str,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)

    with pytest.raises(PortfolioExportRejected, match="full lowercase Git SHAs"):
        build_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            producer_commit=commit,
            producer_tree=tree,
        )


def test_rejects_stale_approval_and_unsafe_output(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)
    stale = approval.model_copy(update={"artifact_sha256": "f" * 64})

    with pytest.raises(PortfolioExportRejected, match="does not bind"):
        build_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=stale,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )
    with pytest.raises(PortfolioExportRejected, match="repository-relative"):
        export_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            output=Path("../escape.json"),
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )


def test_rejects_contract_lock_and_identity_drift(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)
    lock_path = repository / "portfolio/contracts-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["source_commit_sha"] = "f" * 40
    lock_path.write_text(json.dumps(lock), encoding="utf-8")

    with pytest.raises(PortfolioExportRejected, match="contracts lock"):
        build_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )

    lock_path.write_text(
        (Path(__file__).resolve().parents[2] / "portfolio/contracts-lock.json").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    identity_path = repository / "portfolio/atlasbridge-id-map.json"
    identity = json.loads(identity_path.read_text(encoding="utf-8"))
    identity["local_case_id"] = "WRONG-CASE-001"
    identity_path.write_text(json.dumps(identity), encoding="utf-8")

    with pytest.raises(PortfolioExportRejected, match="local_case_id"):
        build_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )


def test_rejects_duplicate_control_keys_and_invalid_pack_without_output_side_effects(
    service_factory: Callable[..., ReviewService],
    submission_factory: Callable[..., ApprovalSubmission],
    repository: Path,
) -> None:
    review, approval = _approved_run(service_factory, submission_factory, repository)
    lock_path = repository / "portfolio/contracts-lock.json"
    original_lock = lock_path.read_text(encoding="utf-8")
    lock_path.write_text(
        original_lock.replace(
            '"schema_version": "1.0.0",',
            '"schema_version": "1.0.0",\n  "schema_version": "1.0.0",',
        ),
        encoding="utf-8",
    )

    with pytest.raises(PortfolioExportRejected, match="duplicate JSON key"):
        build_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )

    lock_path.write_text(original_lock, encoding="utf-8")
    (repository / "case/source-manifest.json").write_text("{}", encoding="utf-8")
    output = Path("new-parent/requirements-assessment.json")
    with pytest.raises(PortfolioExportRejected, match="source pack could not be loaded safely"):
        export_requirements_assessment(
            repository_root=repository,
            review=review,
            approval=approval,
            output=output,
            producer_commit=COMMIT_SHA,
            producer_tree=TREE_SHA,
        )
    assert not (repository / output.parent).exists()
