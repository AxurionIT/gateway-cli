# Receipt Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Preserve managed receipts across filesystem aliases and symlinked receipts without losing unrelated entries.

**Architecture:** Match existing destination parents using filesystem identity, rejecting ambiguous identities. Resolve receipt targets for atomic publication and lock writers using the same stable resolved target, acquiring both resource locks non-blockingly with retries to avoid circular waits.

**Tech Stack:** Python 3.11+, unittest, stdlib filesystem and OS locks.

**Spec:** `docs/superpowers/specs/2026-12-02-receipt-compatibility-design.md`

## Global Constraints
- Legacy migration by hash is single-use; do not adopt untrusted different hashes.
- Preserve files and symlinks; do not silently overwrite unknown data.
- Rollback to older installer after migration and simultaneous older/newer installers are unsupported.
- No external network or real inference during tests. After validation, create a local commit and push the branch as explicitly requested; do not publish a release.
- Native Windows validation remains required before stable release.

## Review Focus
- Same directory spelled with different case on case-insensitive filesystem resolves to one receipt entry.
- Distinct directories differing only by case remain separate on case-sensitive filesystem.
- Dangling receipt symlink fails safely without destroying link or unrelated data.
- Two homes sharing one symlink target serialize receipt updates and retain both entries.
- Missing or ambiguous old destination paths do not authorize a different executable.

### Task 1: Destination identity

**Files:** `gateway_cli/opencode_install.py`, `tests/test_opencode_install_regression.py`.

- [ ] Add failing filesystem-backed tests for aliases to same directory and separate case-sensitive directories; skip only when filesystem lacks applicable behavior. Test ambiguity and missing old paths as fail-safe.
- [ ] Run tests and confirm failure corresponds to duplicated identity.
- [ ] Match existing registered parent identities with `samefile` or equivalent while retaining distinct entries; reject ambiguous matches.
- [ ] Run focused tests and existing legacy-migration/interruption cases.

### Task 2: Receipt target and lock

**Files:** `gateway_cli/opencode_install.py`, `tests/test_opencode_install_regression.py`.

- [ ] Add failing tests for legacy and v2 receipt symlinks, broken link, and deterministic two-process shared-target updates; assert links and both entries remain intact.
- [ ] Run tests and confirm expected failures.
- [ ] Resolve the receipt target safely before publication and lock based on its stable target, acquiring both locks without circular waits; fail safely on unsupported link states.
- [ ] Run focused tests including process death, errors, prior migration and shared target.

### Task 3: Document and validate

**Files:** `README.md`; tests if documentation or command behavior requires them.

- [ ] Document that rollback to older installers after migration and simultaneous old/new installers are unsupported and can lose receipt entries; clarify that locks are cooperative and preserve the beta version.
- [ ] Run `python3 -B -m unittest tests.test_opencode_install_regression -v` on macOS, full suite in network-disabled Linux container, and `git diff --check`.
- [ ] Obtain independent review of identity, locking, migration and compatibility. Record untested Windows and real-kit integration as stable-release blockers.
