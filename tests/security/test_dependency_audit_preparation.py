from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / "scripts" / "prepare_dependency_audit.py"
SPEC = importlib.util.spec_from_file_location("dependency_audit_under_test", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load the dependency-audit preparation script")
audit = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = audit
SPEC.loader.exec_module(audit)


def _export() -> str:
    return (
        "jsonschema==4.26.0 \\\n"
        "    --hash=sha256:" + "a" * 64 + "\n"
        "rfc8785==0.1.4 \\\n"
        "    --hash=sha256:"
        + "b" * 64
        + "\n"
        + audit.CONTRACT_LINE
        + audit.CONTRACT_HASH_LINE
        + audit.CONTRACT_VIA_LINE
    )


def test_removes_only_the_exact_github_contracts_wheel() -> None:
    prepared = audit.prepare(_export())

    assert "jsonschema==4.26.0" in prepared
    assert "rfc8785==0.1.4" in prepared
    assert "transformation-portfolio-contracts @" not in prepared


def test_rejects_contract_hash_drift() -> None:
    raw = _export().replace(audit.CONTRACT_SHA256, "f" * 64)

    with pytest.raises(ValueError, match="hash"):
        audit.prepare(raw)


def test_rejects_an_additional_direct_reference() -> None:
    raw = _export() + "another-package @ https://example.test/package.whl\n"

    with pytest.raises(ValueError, match="unexpected direct reference"):
        audit.prepare(raw)


def test_upgrades_the_immutable_baseline_audit_set_without_suppression() -> None:
    raw = _export().replace(
        audit.CONTRACT_LINE + audit.CONTRACT_HASH_LINE + audit.CONTRACT_VIA_LINE,
        audit.LEGACY_GITPYTHON_BLOCK,
    )

    prepared = audit.prepare(raw, baseline_v0_1=True)

    assert audit.LEGACY_GITPYTHON_BLOCK not in prepared
    assert audit.SECURE_GITPYTHON_BLOCK in prepared
    assert "jsonschema==4.26.0" in prepared
    assert "rfc8785==0.1.4" in prepared


def test_rejects_immutable_baseline_gitpython_hash_drift() -> None:
    raw = audit.LEGACY_GITPYTHON_BLOCK.replace("4ccf7d73", "00000000")

    with pytest.raises(ValueError, match="GitPython pin or hashes changed"):
        audit.prepare(raw, baseline_v0_1=True)
