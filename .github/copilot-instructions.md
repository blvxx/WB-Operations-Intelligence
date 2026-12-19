# Copilot Instructions — WB Operations Intelligence

Read AGENTS.md, README.md, docs/ARCHITECTURE.md, docs/DATA_CONTRACT.md, docs/WILDBERRIES_API.md, docs/OPERATIONS.md, the selected src module and its tests before editing.

## Non-negotiable boundaries
- This is a local-first MVP with synthetic demo data, CSV import and read-only Wildberries API exports. Scheduled synchronization and canonical provider mapping are not implemented unless explicitly added and verified.
- Keep raw API staging, typed source landings and canonical business tables separate. Staging and typed landing must never mutate canonical orders, sales or physical stock.
- Preserve provider-native identifiers, timestamps, status meanings, prices and transit metrics. Never coerce ambiguous source fields into canonical data.
- Never store or log WB tokens. account_scope is a non-secret local alias.
- Collect serially with bounded paging, pacing, retries and resumable checkpoints. Do not parallelize or bypass API limits.
- Raw pages are immutable and checksum-backed. Schema drift diagnostics may expose field names/types/counts only, never raw values.
- Use synthetic fixtures; do not commit seller exports, real account data, database files or secrets.
- Keep CSV import validation transactional and reconciliation fail-closed when source completeness is not proven.

## Verification
Run Ruff and the focused pytest suite; run SQLite backup/restore and collection/staging tests when affected. Check Python 3.11 and 3.12 CI. Document source and behavior limits explicitly.
