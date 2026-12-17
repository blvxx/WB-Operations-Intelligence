# Contributing

Thank you for taking the time to improve WB Operations Intelligence.

This repository is a local-first engineering demo. Contributions should preserve reproducibility, transparent data semantics and safe handling of seller data.

## Development setup

Requirements: Python 3.11 or 3.12.

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

## Before opening a pull request

Run the same quality checks as CI:

```bash
ruff check src tests app.py
pytest
```

Use the deterministic synthetic dataset and files under `examples/` for tests and demonstrations. Tests must not require a live Wildberries token or contact a seller account.

## Data-integrity rules

- Keep imports deterministic and transactional: invalid input must not replace a previously accepted dataset.
- Preserve source provenance and make data-quality failures visible.
- Never mark `inventory_movements_complete=true` unless the supplied ledger covers every stock-changing event for the full reconciliation period and scope.
- Do not infer a verified stock discrepancy from snapshots and sales alone. Preserve the explicit `not_verifiable` state when source coverage is incomplete.
- Keep API integration read-only unless a separately reviewed feature explicitly requires otherwise.
- Add tests for boundary conditions, malformed input, missing source coverage and failure paths when changing import, reconciliation or API behavior.

## Pull request checklist

- [ ] The change has a clear problem statement and reproducible steps.
- [ ] Tests cover the changed behavior and relevant failure paths.
- [ ] `ruff check src tests app.py` and `pytest` pass locally.
- [ ] Documentation and both README versions reflect the actual behavior.
- [ ] No tokens, personal data, seller exports or generated database files are included.
- [ ] Any new limitation or heuristic is stated explicitly.

By submitting a contribution, you confirm that you have the right to submit it under the repository's existing MIT license.
