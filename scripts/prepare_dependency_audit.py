#!/usr/bin/env python3
"""Prepare strict release audit sets without suppressing non-PyPI or legacy pins."""

from __future__ import annotations

import argparse
from pathlib import Path

CONTRACT_URL = (
    "https://github.com/DameurMounir/transformation-portfolio-contracts/"
    "releases/download/v1.0.0/"
    "transformation_portfolio_contracts-1.0.0-py3-none-any.whl"
)
CONTRACT_SHA256 = (
    "b4ccab6f65443bc29dcc065ddd6c74e2952ba7e8d1ab2c518433eec1c29853a9"  # pragma: allowlist secret
)
CONTRACT_LINE = f"transformation-portfolio-contracts @ {CONTRACT_URL} \\\n"
CONTRACT_HASH_LINE = f"    --hash=sha256:{CONTRACT_SHA256}\n"
CONTRACT_VIA_LINE = "    # via requirements-quality-agent\n"
LEGACY_GITPYTHON_BLOCK = (
    "gitpython==3.1.57 \\\n"
    "    --hash=sha256:4ccf7d73c10f5c9e76043fbb2675ac5a1b3ff5b41e648f56bcbed5f63792ecaf \\\n"
    "    --hash=sha256:c493ec57c0ef6b19743798b6a5af859c71814b524e7e6f97baa2f8e658961488\n"
)
SECURE_GITPYTHON_BLOCK = (
    "gitpython==3.1.59 \\\n"
    "    --hash=sha256:0a1475cfdc38a5bfba1a3e9a4a9da52a39749ecec322b772915c019f94e5b7e4 \\\n"
    "    --hash=sha256:67a82f537384578643624c8b2c531938a9b82be431663e575dcf638526631d4c\n"
)


def prepare(raw: str, *, baseline_v0_1: bool = False) -> str:
    """Prepare the current or immutable-baseline dependency set for strict audit."""

    lines = raw.splitlines(keepends=True)
    direct_references = [line for line in lines if " @ https://" in line]
    expected_references = [] if baseline_v0_1 else [CONTRACT_LINE]
    if direct_references != expected_references:
        raise ValueError("audit export contains an unexpected direct reference")
    if baseline_v0_1:
        if raw.count(LEGACY_GITPYTHON_BLOCK) != 1:
            raise ValueError("immutable v0.1.0 GitPython pin or hashes changed")
        raw = raw.replace(LEGACY_GITPYTHON_BLOCK, SECURE_GITPYTHON_BLOCK)
        lines = raw.splitlines(keepends=True)
    else:
        try:
            index = lines.index(CONTRACT_LINE)
        except ValueError as exc:
            raise ValueError("pinned contracts wheel is missing from the audit export") from exc
        if lines[index : index + 3] != [
            CONTRACT_LINE,
            CONTRACT_HASH_LINE,
            CONTRACT_VIA_LINE,
        ]:
            raise ValueError("pinned contracts wheel URL, hash, or provenance comment changed")
        del lines[index : index + 3]
    result = "".join(lines)
    if "transformation-portfolio-contracts @" in result:
        raise ValueError("contracts direct reference was not removed exactly once")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("raw_export", type=Path)
    parser.add_argument("audit_export", type=Path)
    parser.add_argument(
        "--baseline-v0-1",
        action="store_true",
        help="replace the immutable v0.1.0 GitPython pin with its hash-pinned security overlay",
    )
    args = parser.parse_args(argv)
    raw = args.raw_export.read_text(encoding="utf-8")
    prepared = prepare(raw, baseline_v0_1=args.baseline_v0_1)
    args.audit_export.write_text(prepared, encoding="utf-8", newline="\n")
    if args.baseline_v0_1:
        print("PASS: v0.1.0 audit set uses the hash-pinned GitPython security overlay")
    else:
        print(
            "PASS: excluded only the digest-pinned GitHub contracts wheel; "
            "all PyPI and transitive dependencies remain auditable"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
