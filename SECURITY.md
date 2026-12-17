# Security Policy

## Scope

WB Operations Intelligence is a local-first demonstration project. It includes a read-only Wildberries API adapter, a local SQLite database, a Streamlit dashboard and a read-only FastAPI surface. It is not a hardened, authenticated multi-tenant service.

## Protect credentials and seller data

- Keep `WB_API_TOKEN` in a local environment variable or an untracked secret file.
- Never commit tokens, cookies, seller identifiers, raw seller exports, database files or unredacted logs.
- Do not paste credentials or private seller data into public issues, pull requests or discussions.
- Use synthetic data when creating bug reports and test cases.
- Do not expose the local dashboard or API to an untrusted network. Read-only endpoints are not a substitute for authentication or network access controls.

## Reporting a vulnerability

Please do not publish an exploitable vulnerability before the maintainer has had an opportunity to investigate it.

Use GitHub's private vulnerability reporting feature for this repository when it is available. Otherwise, contact the maintainer through the GitHub profile: https://github.com/blvxx.

Include the affected commit or file, impact, prerequisites, a minimal reproduction and a suggested mitigation when possible. Redact tokens, personal information and seller data from all evidence.

## Response expectations

This is a portfolio project maintained on a best-effort basis; no response-time SLA is promised. Reports will be assessed for reproducibility, impact and a safe remediation path.
