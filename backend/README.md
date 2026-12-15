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
python -m app.scan_ocr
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

### Advertisement category library

Open **Category Master** in the sidebar to browse 143 built-in topics and any topics your organization has added. Expand a row to see its subcategories and keywords. Search in Hindi or English across names, categories, keywords and ad types. The server returns one page of 10, 25, 50 or 100 topics at a time.

Admins and analysts can use **Add topic** to enter a topic name, a primary category, an ad type and one or more subcategories. Separate keywords with commas or new lines. Saved topics appear first and apply to subsequent page analyses in the same organization, including jobs running in separate workers. Viewers have read-only access.

Run `alembic upgrade head` before deploying. Migration `0006` seeds the shared defaults from `app/ad_topics.json`. The authenticated `GET /api/ad-categories?q=school&offset=0&limit=10` endpoint returns `topics`, `total`, `offset`, `limit` and `ad_types`. The add form uses `POST /api/ad-categories`. Custom topics are stored in the database and require no restart.

`app/ad_decision.py` checks the matched topic alongside layout, branding, direct contacts, offers, calls to action, signatures, formal notice language and reporting cues. Topic matches alone do not create ads. The winning category, subcategory and ad type fill columns 12 through 14 in the existing 15-column register. Uploads already processed keep their saved rows until rechecked.

Run `python -m unittest tests.test_flow tests.test_ad_master tests.test_ad_decision tests.test_ad_intelligence` to check both languages, negative cases and the upload-to-Excel flow.

Automatic outlines require promotional text, a service or business listing with contact details, or a paid notice. Photos, colored panels and model scores can propose regions for inspection. A proposal needs supporting text inside the region before it appears in the viewer and register. Image-only branding and hard-to-read ads can be missed.

To preview fresh local detection on a completed upload, run `python -m tools.recheck_ads <newspaper-id>` from the backend directory with its virtual environment active. Check the proposed names and boundaries. To apply the preview, repeat the command with `--apply <old-count> <new-count>` using the two counts it printed. This hides the previous automatic detections for that upload, keeps their history, and preserves reviewed and manually edited ads. The tool leaves news and the original upload in place.

PyMuPDF supplies native text, spatial blocks, page renders and crops. PaddleOCR is the OCR fallback for scanned pages; the first OCR run may download its recognition models. Set `PADDLEOCR_LANG` to a supported PaddleOCR language code when processing another primary language. Tune `NATIVE_MIN_CHARS`, `MAX_PDF_MB`, `MAX_PAGES` and `PAGES_PER_TASK` as needed. A whitespace-based reading-order algorithm processes text columns. Scan quality, complex ad boundaries and unusual layouts need validation on representative newspapers.

For separate newspaper block boundaries, set `YOLO_MODEL` to a trained Ultralytics YOLO `.pt` layout model. YOLO boxes become individual content blocks and OCR text is assigned to the smallest containing box. Optional settings are `YOLO_CONFIDENCE`, `YOLO_IOU`, and comma-separated `YOLO_CLASSES`. The model must be trained with separate block annotations; a generic pretrained object-detection model will not reliably split newspaper text columns.

Configure `AI_BASE_URL`, `AI_MODEL` and `AI_API_KEY` for a multimodal chat-completions service with JSON-object output. Selected region text, coordinates and limited-size image-region crops go to the provider. Outputs must pass the versioned extraction contract and reference every input region exactly once. Missing cloud configuration routes blocks into the manual review queue. A reviewer can submit a `finding` describing the block (local block index 0). Provider errors fail the analysis stage visibly after bounded attempts. Original page text, source blocks, extraction runs and correction history remain available.

`RENDER_MAX_PX` controls the longest dimension of each viewer page image (default `2600`); it affects both the saved page render and OCR input, so verify OCR quality on representative scans before lowering it. OCR uses the existing process-local PaddleOCR model and passes PyMuPDF's RGB pixel buffer directly to inference to avoid a PNG/PIL/NumPy round trip. Calls to a shared model are serialized for safety. Native text remains the first route; pdfplumber and PaddleOCR are only used when native text is unusable.

`LOCAL_WORKER_ENABLED` defaults to `1` and runs the built-in in-process queue worker. Set it to `0` for API-only/test processes where jobs are managed separately. The worker's polling loop now shuts down with the FastAPI lifespan.

### Fast Hindi and English OCR

For Hindi newspapers with legacy font encodings, install the fast Tesseract models once from the backend directory. These files are local to each installation.

```powershell
New-Item -ItemType Directory -Force data/tessdata
foreach ($lang in 'hin','eng') {
    Invoke-WebRequest -UseBasicParsing -Uri "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/$lang.traineddata" -OutFile "data/tessdata/$lang.traineddata"
}
```

Set `OCR_TESSDATA_DIR` to use an existing model directory. Without a Tesseract executable, PyMuPDF reads ad crops using the same models. Its OCR lines have no confidence scores. Set `AD_OCR_ENGINE=paddle` to use PaddleOCR for ad crops.

With PostgreSQL, Windows defaults to at most two page workers. Set `PAGE_WORKERS=1` for sequential processing on low-memory machines. After an interruption, the dispatcher checks for expired three-minute leases and skips jobs with locked steps. Queued uploads take priority over interrupted jobs. Completed steps are retained.

When a new file or URL upload is accepted, it cancels the same user's queued and running newspaper jobs in that organization. The worker checks for cancellation while OCR runs and stops the job's child processes. Cancelled jobs remain visible in history and cannot resume automatically or through retry. Completed newspapers, scheduled imports, exports and other users' jobs are unaffected.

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

### Scanned Hindi and English newspapers

Run `python -m app.scan_ocr` once to download and verify two PP-OCRv5 ONNX models in `data/ocr-models/`. Page pixels stay local. With `PADDLEOCR_LANG=hi` the worker reads image-only scans using RapidOCR. Missing models, an inference failure or an empty result use PaddleOCR. Set `SCAN_OCR_ENGINE=paddle` to force that path. Selectable PDF text and the legacy font recovery path remain independent.

PostgreSQL workers check available RAM before starting multiple OCR processes. SQLite uses a single writer. `PAGE_WORKERS` and `OCR_CPU_THREADS` override the automatic limits. Avoid increasing both together on a laptop.

An identical page render from the same uploader and organization can reuse the original text blocks if dimensions and OCR settings match. Each upload gets fresh page IDs, analysis, ad crops and register rows. Set `OCR_REUSE=0` for cold benchmarks. The job endpoint exposes `extracted` for pages read and `done` for pages fully analyzed. Page metrics include the OCR engine, reuse flag when applicable, and stage timings.

Use a clean test organization for each throughput run. Set `BENCHMARK_TOKEN` to its analyst bearer token and run `python tools/load_workload.py path/to/representative_pdfs`. It submits 5–50 PDFs and reports completed pages, elapsed time, throughput and errors. Extraction runs capture provider token usage when returned. Apply your provider's billing rates for a deployment cost estimate.

For accuracy, annotate each page independently with its original text and the bounding box, category and printed advertiser of each region. Supply a JSON array such as:

```json
[{"newspaper_id":"<processed UUID>","page":1,"language":"hi","text":"मूल पाठ","regions":[{"bbox":[20,30,180,120],"category":"advertisement","company":"मुद्रित नाम"}]}]
```

Run `python -m app.benchmark ORGANIZATION_UUID annotations.json` against the test database. The report is grouped by language. Layout uses one-to-one matches at IoU ≥ 0.5. Classification includes missing and spurious regions in per-class F1. OCR character accuracy applies to OCR pages. Missing denominators return null. Compare results against the blueprint's acceptance targets on the supported languages and document types.

