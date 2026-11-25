# Newspaper Intelligence backend

FastAPI API, PostgreSQL relational schema and migrations, Redis/Celery processing, private S3-compatible assets, multilingual PDF extraction, review and XLSX reporting. The API's interactive client is available at `/docs`.

## Start locally

Requires Docker with Compose. From this directory on Windows:

```powershell
Copy-Item .env.example .env
```

Set unique database, storage and signing secrets in `.env`. Use alphanumeric passwords for the Compose database URL. Set `PUBLIC_API_URL` to the API origin users will open from Excel. Then run:

```powershell
docker compose up --build -d
docker compose exec api python -m app.bootstrap "My Newsroom" admin@example.com
```

Enter a password of at least 12 characters. Keep the **organization ID** printed by the command. Open http://localhost:8000/docs and use `POST /api/auth/login` with email, password and organization ID. The local browser receives an HTTP-only cookie. API clients can use the returned bearer token. Set `COOKIE_SECURE=1` behind production HTTPS. Roles are evaluated from current membership on each authenticated request.

## Process a newspaper

1. Submit a multipart PDF to `POST /api/newspapers/upload` with name, optional edition and ISO publication date. Same-organization uploads with identical bytes return the original paper/job. To ingest a URL, an administrator first registers the authorized **direct HTTPS PDF URL** at `POST /api/sources`. The adapter checks robots policy and public addresses, pins the connection to the validated address and requires a direct response. HTML viewers and paywalled e-papers need a dedicated authorized adapter.
2. Poll `GET /api/jobs/{id}` or subscribe to `/events`. Beat dispatches durable queued jobs every 30 seconds. Celery processes bounded page batches and checkpoints extraction and analysis independently. A failed stage records the page and error. Fix the cause and call `POST /api/jobs/{id}/retry`.
3. Open the newspaper's pages and blocks. Coordinates are in displayed-page PDF points, top-left origin, after rotation. Scale x and y by the render-to-page dimension ratios. Ad crops, contacts and the original PDF require scoped asset access.
4. Search news, ads and companies. Inspect evidence and resolve review tasks. Company matching checks normalized advertiser name plus phone, email or website for automatic linking. An ambiguous candidate remains reviewable. Explicit company merges record the affected links and can be undone.
5. Submit `{"newspaper_ids":["<id>"]}` to `POST /api/reports/export`. Poll that job and open `GET /api/reports/{export_id}/download`. Workbooks contain eight sheets, numeric dimensions, dates, filters and stable source links. Source links require a browser session in the issuing organization. Temporary download tickets expire after five minutes.

## Extraction and AI settings

PyMuPDF supplies native text, spatial blocks, page renders and crops. Tesseract is the OCR fallback, with English and Hindi data installed in the worker image. Tune `OCR_LANGS`, `NATIVE_MIN_CHARS`, `MAX_PDF_MB`, `MAX_PAGES` and `PAGES_PER_TASK` as needed. Additional scripts require matching OCR data. A whitespace-based reading-order algorithm processes text columns. Scan quality, complex ad boundaries and unusual layouts need validation on representative newspapers.

Configure `AI_BASE_URL`, `AI_MODEL` and `AI_API_KEY` for a multimodal chat-completions service with JSON-object output. Selected region text, coordinates and limited-size image-region crops go to the provider. Outputs must pass the versioned extraction contract and reference every input region exactly once. Missing cloud configuration routes blocks into the manual review queue. A reviewer can submit a `finding` describing the block (local block index 0). Provider errors fail the analysis stage visibly after bounded attempts. Original page text, source blocks, extraction runs and correction history remain available.

## Database relationships

```mermaid
erDiagram
    ORGANIZATION ||--o{ MEMBERSHIP : grants
    USER ||--o{ MEMBERSHIP : holds
    ORGANIZATION ||--o{ NEWSPAPER : owns
    NEWSPAPER ||--o{ PAGE : contains
    PAGE ||--o{ CONTENT_BLOCK : locates
    NEWS_ARTICLE ||--o{ ARTICLE_PARAGRAPH : orders
    ARTICLE_PARAGRAPH ||--o{ PARAGRAPH_BLOCK : references
    CONTENT_BLOCK ||--o{ PARAGRAPH_BLOCK : supplies
    PAGE ||--o{ ADVERTISEMENT : contains
    COMPANY o|--o{ ADVERTISEMENT : advertises
    ADVERTISEMENT ||--o{ COMPANY_CONTACT : evidences
    CONTENT_BLOCK ||--o{ FIELD_EVIDENCE : anchors
    EXTRACTION_RUN ||--o{ FIELD_EVIDENCE : produces
    NEWSPAPER ||--o{ PROCESSING_JOB : schedules
    PROCESSING_JOB ||--o{ JOB_STEP : checkpoints
```

A company can appear in multiple publications and editions. A contact retains its originating ad even when its company link is corrected. Article continuations link to the first segment while retaining separate page coordinates. Canonical IDs use UUIDs. Source files and renders are content-addressed within the organization. Search uses typed relational columns. Raw provider captures, box coordinates and audit snapshots use JSONB in PostgreSQL.

## Data and deployment

The initial Alembic revision creates the relational schema in `app/schema_v1.py`. Future revisions should preserve this baseline. Each organization owns its newspapers, records and assets. Shared datasets must filter on organization before exposing data. The default Compose stack uses separate API, worker, scheduler, migration, PostgreSQL, Redis and SeaweedFS services. Run a single scheduler. Private storage and database have no published host ports. Set up TLS, backups, retention and infrastructure alerts before hosting. The local Compose profile binds the API on loopback.

## Tests

Use Python 3.12, install `requirements.txt`, then run from this directory:

```shell
python -m unittest discover -s tests -v
```

The integration suite migrates a temporary SQLite database and uses private temporary filesystem assets. Set `NEWSPAPER_TEST_DB` to a disposable PostgreSQL URL to exercise the same flows on PostgreSQL. Tests invoke the Celery task directly. Live cloud inference, the external e-paper source, S3 service and message delivery require deployment credentials/services. The sample PDFs and mock responses exercise behavior; production accuracy requires independently annotated pages.

## Benchmark a deployment

Use a clean test organization for each throughput run. Set `BENCHMARK_TOKEN` to its analyst bearer token and run `python tools/load_workload.py path/to/representative_pdfs`. It submits 5–50 PDFs and reports completed pages, elapsed time, throughput and errors. Extraction runs capture provider token usage when returned. Apply your provider's billing rates for a deployment cost estimate.

For accuracy, annotate each page independently with its original text and the bounding box, category and printed advertiser of each region. Supply a JSON array such as:

```json
[{"newspaper_id":"<processed UUID>","page":1,"language":"hi","text":"मूल पाठ","regions":[{"bbox":[20,30,180,120],"category":"advertisement","company":"मुद्रित नाम"}]}]
```

Run `python -m app.benchmark ORGANIZATION_UUID annotations.json` against the test database. The report is grouped by language. Layout uses one-to-one matches at IoU ≥ 0.5. Classification includes missing and spurious regions in per-class F1. OCR character accuracy applies to OCR pages. Missing denominators return null. Compare results against the blueprint's acceptance targets on the supported languages and document types.

