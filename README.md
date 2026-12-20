# Fogrights

Tamper-evident flight disruption evidence vault and deterministic DGCA passenger-rights decision-support engine built for **WeMakeDevs × AWS Winter Hacks 2026**.

> **Disclaimer:** Decision support only, not legal advice. **Tamper-evident, not legally immutable** — application-layer hash chains share the Lambda/DynamoDB write boundary, and S3 Object Lock (`GOVERNANCE` mode) enforces retention rather than statutory legal finality.

## Architecture

- **Frontend (AWS Amplify Hosting):** Static HTML/CSS/JS (`frontend/index.html`, `frontend/verify.html`, `frontend/app.js`, `frontend/styles.css`) served over HTTPS. All verdicts are fetched from `POST /evaluate` (no local JS mirror).
- **API & Router (`RouterFunction`, Python 3.14, Lambda Function URL):** Handles `GET /health`, `POST /evaluate` and `POST /packet` (both stateless), `POST /cases`, `POST /verify`, and bearer-token-authenticated `/cases/{id}`, `/presign`, `/manifest`, `/evaluate`, and `/cases/{id}/packet` (grievance packet built server-side from the engine and the real evidence chain).
- **Evidence Vault (`EvidenceBucket`, S3):** Private bucket (`fogrights-vault-466039304672-ap-southeast-2`) with versioning enabled and Object Lock (`GOVERNANCE` default retention) under `evidence/`.
- **Hash Chain (`EvidenceChainTable`, DynamoDB):** Stores case metadata (`seq = 0`, SHA-256 hashed capability token) and per-upload hash-chain entries (`seq >= 1`) appended by `OnUploadFunction` on `s3:ObjectCreated:*` (`evidence/` prefix) with idempotency and conditional retry.

## Region & Endpoints

- **AWS Region:** `ap-southeast-2` (Sydney)
- **Lambda Function URL:** `https://m2nqyvkx4kir2eiqrvkqrwtnki0nnhub.lambda-url.ap-southeast-2.on.aws`
- **Hosted Frontend (Amplify):** `<YOUR_AMPLIFY_URL>` (app: `fogrights191226`)

## Deploy Steps

1. Authenticate AWS CLI (`aws login` or SSO) and verify `ap-southeast-2` in `samconfig.toml`.
2. Build and deploy backend:
   ```powershell
   sam build
   sam deploy
   ```
3. Run tests:
   ```powershell
   python -m pytest
   ```
4. Deploy frontend on AWS Amplify with **Root directory:** `frontend`, **Output directory:** `.`, and no-op build commands.

## Known Limits & Unverified Rules

- **CAR verification status:** Part IV rules (delays 3.4, cancellations 3.3, denied boarding 3.2, downgrade 3.5, exemptions 1.4/1.5) were re-checked against the Part IV PDF in `docs/` (see [docs/RULES_TABLE.md](docs/RULES_TABLE.md)). **Part II (refund timelines such as 7 days / 14 working days) is not in the repo and remains unverified.**
- **Not modeled / judgment calls:**
  - Meal and hotel thresholds (CAR 3.4.1, 3.4.3) are measured from the published scheduled time; a later revision does not restart the clock.
  - Cancellation notice between 2 weeks and 24 hours: the CAR wording (3.3.1 vs 3.3.2) is ambiguous. The engine shows refund or alternate flight only, with a warning.
  - "Between 2000 and 0300 hrs" (CAR 3.4.3): both ends are counted as inside the window, with a warning when a flight sits exactly on a boundary.
  - Foreign carriers (CAR 1.2, 3.6.1) and a standalone connecting-leg disruption type are out of scope (`OUT_OF_SCOPE`).
  - `as_of` filters event-sourced notices rather than recomputing elapsed live delay.
- **Security & integrity caveats:**
  - `evidence_types` on `/evaluate` is caller-supplied.
  - `verify_file_hash` uses a table scan.
  - Capability tokens currently appear in query params (`?case=...&token=...`).
  - S3/Function URL CORS (`*`) should be restricted after smoke testing.
- **Cleanup:** Object Lock versions block `sam delete` unless governance retention is bypassed or tested in a throwaway bucket.

## Documentation

- AI disclosure: [AI_DISCLOSURE.md](AI_DISCLOSURE.md)
- Rules mapping & PDF checklist: [docs/RULES_TABLE.md](docs/RULES_TABLE.md)
- Engine input/output schema: [docs/ENGINE_SCHEMA.md](docs/ENGINE_SCHEMA.md)
- Demo scenarios: [demo/scenarios/](demo/scenarios/)