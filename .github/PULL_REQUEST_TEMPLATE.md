## What changed?

Describe the CLI, API client, raw staging, typed source landing, canonical model, reconciliation or dashboard behavior changed.

## Verification

- [ ] Focused tests pass.
- [ ] Ruff passes.
- [ ] Raw staging remains immutable and checksum-backed.
- [ ] Typed landing remains separate from canonical business tables.
- [ ] Reconciliation fails closed on incomplete or unverifiable source data.
- [ ] API requests remain read-only, serial, bounded and rate-limited.
- [ ] No tokens, seller exports or real account data added.
- [ ] README/docs/data contract updated for changed behavior.

**Commands and results:**

## Risk / rollback

