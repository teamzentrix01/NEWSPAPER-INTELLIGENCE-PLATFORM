# Newspaper Intelligence backend

FastAPI API, SQLite/PostgreSQL relational storage, PDF extraction and OCR, review, and XLSX reporting. The API's interactive client is available at `/docs`.

## Start locally

Requires Python 3.12. The default local setup uses SQLite and stores PDFs, page renders, PaddleOCR models, and crops in `backend/data/`; it does not require Docker, PostgreSQL, or S3. Work from this directory in PowerShell. The existing `.venv` should be used for all Python commands:

```powershell
.\.venv\Scripts\Activate.ps1
python --version
python -m pip --version
```

Install dependencies and update the schema when needed:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
alembic upgrade head
```

Keep your existing `.env`; do not replace it with `.env.example`. The example file is a credential-free template for a new setup. PaddlePaddle 3.2 CPU and PaddleOCR 3.x are declared in `requirements.txt`; its official CPU wheel index is included there. For a GPU or another platform, follow the [official PaddlePaddle installation instructions](https://www.paddleocr.ai/latest/en/version3.x/paddlepaddle_installation.html) and select the matching runtime. The default `PADDLEOCR_LANG=hi` model supports Hindi and English.

## Development commands

| Task | PowerShell command |
| --- | --- |
| Activate existing environment | `.\.venv\Scripts\Activate.ps1` |
| Start development server with reload | `python run.py` |
| Start without reload | `python -m uvicorn app.api:app --host 127.0.0.1 --port 8000` |
| Install dependencies | `pip install -r requirements.txt` |
| Upgrade pip | `python -m pip install --upgrade pip` |

If PowerShell blocks environment activation, invoke the same environment directly with `\.venv\Scripts\python.exe run.py`. The development server uses `127.0.0.1:8000`, which is also the frontend's default backend URL. Keep the server terminal open while uploads and exports process. If this database has no admin organization yet, run `python -m app.bootstrap "My Newsroom" admin@example.com`, set a password of at least 12 characters, and keep the printed organization ID. Open http://127.0.0.1:8000/docs and use `POST /api/auth/login` with email, password, and organization ID. The local browser receives an HTTP-only cookie. Set `COOKIE_SECURE=1` behind production HTTPS.

## Process a newspaper

1. Submit a multipart PDF to `POST /api/newspapers/upload` with name, optional edition and ISO publication date. Same-organization uploads with identical bytes return the original paper/job. To ingest a URL, an administrator first registers the authorized **direct HTTPS PDF URL** at `POST /api/sources`. The adapter checks robots policy and public addresses, pins the connection to the validated address and requires a direct response. HTML viewers and paywalled e-papers need a dedicated authorized adapter.
2. Poll `GET /api/jobs/{id}` or subscribe to `/events`. The API's background loop dispatches queued jobs and processes bounded page batches, checkpointing extraction and analysis independently. A failed stage records the page and error. Fix the cause and call `POST /api/jobs/{id}/retry`.
3. Open the newspaper's pages and blocks. Coordinates are in displayed-page PDF points, top-left origin, after rotation. Scale x and y by the render-to-page dimension ratios. Ad crops, contacts and the original PDF require scoped asset access.
4. Search news, ads and companies. Inspect evidence and resolve review tasks. Company matching checks normalized advertiser name plus phone, email or website for automatic linking. An ambiguous candidate remains reviewable. Explicit company merges record the affected links and can be undone.
5. Submit `{"newspaper_ids":["<id>"]}` to `POST /api/reports/export`. Poll that job and open `GET /api/reports/{export_id}/download`. Workbooks contain eight sheets, numeric dimensions, dates, filters and stable source links. Source links require a browser session in the issuing organization. Temporary download tickets expire after five minutes.

## Extraction and AI settings

PyMuPDF supplies native text, spatial blocks, page renders and crops. PaddleOCR is the OCR fallback for scanned pages; the first OCR run may download its recognition models. Set `PADDLEOCR_LANG` to a supported PaddleOCR language code when processing another primary language. Tune `NATIVE_MIN_CHARS`, `MAX_PDF_MB`, `MAX_PAGES` and `PAGES_PER_TASK` as needed. A whitespace-based reading-order algorithm processes text columns. Scan quality, complex ad boundaries and unusual layouts need validation on representative newspapers.

For separate newspaper block boundaries, set `YOLO_MODEL` to a trained Ultralytics YOLO `.pt` layout model. YOLO boxes become individual content blocks and OCR text is assigned to the smallest containing box. Optional settings are `YOLO_CONFIDENCE`, `YOLO_IOU`, and comma-separated `YOLO_CLASSES`. The model must be trained with separate block annotations; a generic pretrained object-detection model will not reliably split newspaper text columns.

Configure `AI_BASE_URL`, `AI_MODEL` and `AI_API_KEY` for a multimodal chat-completions service with JSON-object output. Selected region text, coordinates and limited-size image-region crops go to the provider. Outputs must pass the versioned extraction contract and reference every input region exactly once. Missing cloud configuration routes blocks into the manual review queue. A reviewer can submit a `finding` describing the block (local block index 0). Provider errors fail the analysis stage visibly after bounded attempts. Original page text, source blocks, extraction runs and correction history remain available.

`RENDER_MAX_PX` controls the longest dimension of each viewer page image (default `2600`); it affects both the saved page render and OCR input, so verify OCR quality on representative scans before lowering it. OCR uses the existing process-local PaddleOCR model and passes PyMuPDF's RGB pixel buffer directly to inference to avoid a PNG/PIL/NumPy round trip. Calls to a shared model are serialized for safety. Native text remains the first route; pdfplumber and PaddleOCR are only used when native text is unusable.

`LOCAL_WORKER_ENABLED` defaults to `1` and runs the built-in in-process queue worker. Set it to `0` for API-only/test processes where jobs are managed separately. The worker's polling loop now shuts down with the FastAPI lifespan.

### Processing metrics

After migration `alembic upgrade head`, each processed page records stage timings and counts in `processing_metrics`. Authenticated users can read them with `GET /api/jobs/{job_id}/metrics`; results are scoped to the caller's organization. The response includes page render, native extraction, secondary parsing, OCR model initialization/inference, reading order, classification, database cursor execution, storage, and total page times where applicable, plus extraction method and news/ad counts. Database timings cover driver cursor execution, not result fetching or transaction commit. The job record includes PDF opening, total elapsed time, and page metrics. Metrics are diagnostic and do not contain page text or credentials. Existing deployments need the new Alembic revision before processing jobs with this version.

The XLSX exporter now bulk-loads pages, blocks, articles, paragraphs, ads, contacts, jobs and errors before building the workbook. It retains the existing eight worksheets and uses a bounded number of SQL queries instead of issuing lookups inside the page/record loops.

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

The initial Alembic revision creates the relational schema in `app/schema_v1.py`. Future revisions should preserve this baseline. Each organization owns its newspapers, records and assets. Shared datasets must filter on organization before exposing data. The local setup uses SQLite and local filesystem assets. SQLite and the in-process job loop are for a single development instance; multi-instance deployments should use an external database and task infrastructure.

## Tests

Use Python 3.12, install `requirements.txt`, then run from this directory:

```shell
python -m unittest discover -s tests -v
```

The integration suite migrates a temporary SQLite database and uses private temporary filesystem assets. Set `NEWSPAPER_TEST_DB` to a disposable PostgreSQL URL to exercise the same flows on PostgreSQL. Tests invoke the processing functions directly without a broker. Live cloud inference, the external e-paper source and S3 storage require deployment credentials/services. The sample PDFs and mock responses exercise behavior; production accuracy requires independently annotated pages.

## Benchmark a deployment

For an isolated, repeatable single-PDF run that leaves the configured database and asset store untouched, run `python tools/benchmark_pipeline.py path/to/sample.pdf --repeat 3`. Each repetition creates a temporary SQLite database and asset directory, processes the same PDF, generates the XLSX report, and reports wall time, peak working set, per-stage timings, report query count, extraction methods, and output counts. For an apples-to-apples comparison, use the same Python environment, machine, PDF, and repetition count on both revisions. OCR accuracy requires annotated scans; compare those separately with `python -m app.benchmark ORGANIZATION_UUID annotations.json`.

The current local asset set only provides one four-page, native-searchable sample. Its benchmark checks that ad/news counts stay stable and exercises report generation, but it cannot measure PaddleOCR speed/accuracy, mixed Hindi/English scans, small-ad recall, or GPU behavior. Page processing remains serial because extraction and classification currently run inside write transactions and a single PaddleOCR model is shared; adding page-level concurrency before separating those writes or validating scan memory could increase lock contention or inference risk.

Use a clean test organization for each throughput run. Set `BENCHMARK_TOKEN` to its analyst bearer token and run `python tools/load_workload.py path/to/representative_pdfs`. It submits 5–50 PDFs and reports completed pages, elapsed time, throughput and errors. Extraction runs capture provider token usage when returned. Apply your provider's billing rates for a deployment cost estimate.

For accuracy, annotate each page independently with its original text and the bounding box, category and printed advertiser of each region. Supply a JSON array such as:

```json
[{"newspaper_id":"<processed UUID>","page":1,"language":"hi","text":"मूल पाठ","regions":[{"bbox":[20,30,180,120],"category":"advertisement","company":"मुद्रित नाम"}]}]
```

Run `python -m app.benchmark ORGANIZATION_UUID annotations.json` against the test database. The report is grouped by language. Layout uses one-to-one matches at IoU ≥ 0.5. Classification includes missing and spurious regions in per-class F1. OCR character accuracy applies to OCR pages. Missing denominators return null. Compare results against the blueprint's acceptance targets on the supported languages and document types.

