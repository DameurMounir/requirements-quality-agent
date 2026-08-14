# Changelog

All notable changes are recorded here. Released source and artifacts are immutable.

## [0.2.0] - 2026-08-14

### Added

- A fail-closed `RequirementsAssessment.v1` adapter for approved local runs.
- The `portfolio-export` command with exact producer commit and tree bindings.
- Canonical AtlasBridge identity mapping and an exact contracts-release lock.
- Producer conformance, digest, write-once, identity-drift, and CLI tests.
- A deterministic, provenance-attested GitHub release workflow.
- A hash-pinned verification overlay that closes the immutable v0.1.0 baseline without
  suppressing its now-stale GitPython advisory.

### Changed

- The package now pins `transformation-portfolio-contracts` release `v1.0.0` through its
  immutable GitHub release wheel and lockfile digest.

### Preserved

- The original local analysis, approval ledger, report export, and provider-free workflow remain
  independently runnable and unchanged.

## [0.1.0] - 2026-08-02

- Initial public six-milestone requirements-quality case study.
