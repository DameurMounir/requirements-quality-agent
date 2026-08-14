# Portfolio interoperability

## Outcome

Release `v0.2.0` adds one adapter boundary. It converts an already approved local review into a
portable `RequirementsAssessment.v1` artifact for the downstream portfolio stages. It does not
replace the local model, change the approved review artifact, mutate the source pack, or authorize
implementation or release.

The adapter is pinned to:

| Authority | Exact identity |
|---|---|
| Contracts release | `v1.0.0` |
| Contracts source commit | `7362a85f381842d5178fc8b12bad48759fd46ec9` |
| Contracts source tree | `194c5907711559ffeedc4fb11f104e92cabe132d` |
| Contracts wheel SHA-256 | `b4ccab6f65443bc29dcc065ddd6c74e2952ba7e8d1ab2c518433eec1c29853a9` |
| Stage contract | `RequirementsAssessment.v1` / `1.0.0` |

The machine-readable authority is [`portfolio/contracts-lock.json`](../../portfolio/contracts-lock.json).
Because the contracts wheel is intentionally GitHub-only, the dependency-audit preparation step
verifies its one exact URL and SHA-256, excludes only that wheel from PyPI lookup, and retains all
of its transitive dependencies in the strict `pip-audit` set. Schema, conformance, provenance, and
digest checks independently validate the excluded wheel itself.

The release workflow can also close the previously missing `v0.1.0` release without changing its
source commit or tree. Its historical lock resolves GitPython `3.1.57`, which is no longer accepted
by the current advisory gate, so verification installs and audits the exact hash-pinned `3.1.59`
security overlay in [`.github/release-locks/v0.1.0-security-overlay.txt`](../../.github/release-locks/v0.1.0-security-overlay.txt).
The source checkout, tag target, source tree, and built package remain the immutable v0.1.0
baseline; no advisory is ignored or suppressed.

## Export an approved run

Complete the existing local analysis and human review first. Then bind the portable artifact to
the exact released producer source:

```bash
producer_commit="$(git rev-parse 'v0.2.0^{commit}')"
producer_tree="$(git rev-parse 'v0.2.0^{tree}')"

uv run requirements-quality-agent --repo . portfolio-export \
  --run-id RUN-DEMO-001 \
  --output artifacts/01-requirements-assessment.v1.json \
  --producer-commit "$producer_commit" \
  --producer-tree "$producer_tree"
```

The command requires an `APPROVE` decision from the existing one-use local review ledger. It
validates the current source pack, the local approval digest, canonical identity, installed
contracts version, producer release registration, JSON Schema, decision-subject binding, payload
digest, artifact digest, and root chain digest. The target must be a new repository-relative file;
replacement and symlink traversal are rejected.

## Mapping rules

| Local source | Portable field | Rule |
|---|---|---|
| Requirement ID and exact source span | `requirements[]` and `evidence_refs[]` | Preserve IDs, text, file SHA-256, quote SHA-256, and character bounds |
| Open or acknowledged local finding | `NEEDS_CLARIFICATION` | Mark every affected requirement unresolved |
| Resolved local citation | `EvidenceReference.v1` | Export as `SUPPORTS` |
| Unresolved local citation | `EvidenceReference.v1` | Use the exact target requirement span as `INCONCLUSIVE`; never invent evidence |
| Local finding | `Finding.v1` | Preserve type, severity, explanation, target IDs, and an explicit open action |
| Local approval | `HumanDecision.v1` | Preserve actor, round, timestamp, rationale, and bind it to the portable decision subject |
| Local revision proposal under an approved review | `approved_revisions[]` | Preserve proposal ID, original digest, wording, and the same scoped human decision |

The v0.1.0 local model contains requirement kind but no business-priority field. The adapter uses
`MUST` as a conservative interoperability default and records that limitation in every artifact.
It must not be interpreted as a newly authorized prioritization decision.

## Canonical identity

[`portfolio/atlasbridge-id-map.json`](../../portfolio/atlasbridge-id-map.json) maps the local
requirements-quality case to:

- transformation: `ATLASBRIDGE-ONBOARDING-TRANSFORMATION-001`;
- case: `ATLASBRIDGE-ONBOARDING-001`;
- requirements baseline: `ATLASBRIDGE-REQ-001`.

An identity conflict fails closed. Historical local identifiers are not renamed.

## Downstream handoff

The generated artifact is the immutable input to `stakeholder-alignment-agent v0.2.0`. A consumer
must validate it with contracts `v1.0.0`, verify its digests and producer registration, retain the
exact file, and cite its artifact and chain SHA-256 values. It must never import this repository's
private Python modules or rely on its local run database.
