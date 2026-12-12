# Newspaper Intelligence Platform

.\.venv\Scripts\Activate.ps1
python run.py

An admin platform for processing newspaper PDFs and organizing two kinds of intelligence: **advertisement details** (the primary focus) and **news details** (the secondary focus). It keeps every extracted item connected to its newspaper and page so an administrator can inspect the source and review uncertain results.

## Product focus

### 1. Primary focus: advertisement intelligence

For each advertisement, the platform should make it possible to answer:

- **Which newspaper and edition?** Newspaper name, edition and publication date.
- **Which page?** The printed page number where the advertisement appears, with a link to that page in the viewer.
- **How large is it?** Ad width, height and area, plus its share of the page. Dimensions are measured from the PDF page geometry and should include their unit; the page image and ad crop provide visual context.
- **Who is it for / who placed it?** Advertiser or company, industry/audience when identified, and relevant brand or product. “Who is it for?” means the intended audience only when the source or classification supports it; otherwise leave it unknown rather than guessing.
- **What does it say?** Ad headline and extracted text, offer, product and call to action when present.
- **Where is it placed?** Page placement/section and the ad's bounding box, so the source region can be highlighted.
- **How certain is the result?** Extraction confidence and review status, with source evidence available to an administrator.

The ad record is anchored to the newspaper page and its coordinates. Keep the original page available for checking size, placement and classification. Do not assume that every advertiser's intended audience is explicitly printed in the ad.

### 2. Secondary focus: news intelligence

For each news item on a newspaper page, organize:

- **Scope:** National or international. Use another value such as regional/local only if the product's agreed taxonomy supports it; do not force an unclear story into national or international.
- **Heading:** The story headline as printed.
- **Description:** A concise summary of the story, with the original extracted text available for verification.
- **Source location:** Newspaper, edition, publication date and page number, linked to the source page and text blocks.
- **Review information:** Language, confidence and review status where available.

The current data model has a general article `category`, `subcategory`, `section` and `summary`. The national/international distinction should be represented as a clearly named scope classification in the product taxonomy; it is not currently a dedicated database field. Likewise, advertiser audience/market is not currently a dedicated ad field. Treat these as product requirements for implementation rather than claiming they are already extracted fields.

## Optional YOLO advertisement detection

The default analyzer uses layout heuristics + multi-signal rules. Optionally enable Institutional Newspapers **Stage A segmenter + Stage B crop classifier** (Ultralytics YOLO) for advertisement regions. See [docs/AD_YOLO.md](docs/AD_YOLO.md) for setup, CPU notes, and **non-commercial model Terms of Use**.

```powershell
cd backend
pip install -r requirements-yolo.txt
# Accept HF model terms / place best.pt locally, then:
# AD_YOLO_ENABLED=1 in .env
alembic upgrade head
```

## Technical flow: PDF se record tak

Yahan “scan” ka matlab uploaded newspaper PDF ke pages ko parse aur OCR karna hai. Har page ka original render aur extracted content database records se linked rehta hai, taaki admin result ko source page par verify kar sake.

```mermaid
flowchart TD
    A[Admin PDF upload] --> B[FastAPI validation and SHA-256 deduplication]
    B --> C[PDF asset storage and queued database job]
    C --> D[Local background job runner]
    D --> E[PyMuPDF page read and render]
    E --> F{Usable embedded text?}
    F -->|Yes| G[PyMuPDF text blocks]
    F -->|No| H{Usable text from second parser?}
    H -->|Yes| I[pdfplumber text lines]
    H -->|No| J[PaddleOCR text and boxes]
    G --> K[Normalize coordinates and reading order]
    I --> K
    J --> K
    K --> L[Save page image, text blocks, coordinates and language]
    L --> M{Cloud AI configured?}
    M -->|Yes| N[Validate structured AI classification]
    M -->|No| O[Offline keyword rules]
    N --> P[Save news, ads, evidence and review tasks]
    O --> P
    P --> Q[Admin viewer, review and Excel reports]
```

### 1. Upload, validation aur queue

Frontend PDF ko `POST /api/newspapers/upload` par bhejta hai. FastAPI PDF signature aur size check karta hai (`MAX_PDF_MB`, default 50 MB), phir SHA-256 hash banata hai. Ek hi organization mein same file dobara upload ho to duplicate newspaper/job create karne ke bajay pehle record ko reuse kiya jata hai. Nayi file ke liye `newspapers` aur `processing_jobs` records bante hain; job `queued` status se shuru hoti hai.

File default local setup mein `backend/data/assets/` ke andar organization-scoped, content-addressed path par save hoti hai. Database mein file ki jagah asset reference, page metadata aur extracted entities store hote hain. Optional PostgreSQL aur S3-compatible storage backend configuration se use kiye ja sakte hain.

### 2. PDF pages ka text extraction aur OCR

FastAPI startup par local background thread start hota hai. Job dispatch cycle ke baad ye lagbhag 2 second rukta hai; scheduled sources ko lagbhag 60 second ke interval par check karta hai. Ek local runner jobs ko serially process karta hai, isliye active PDF processing khatam hone ke baad hi agli polling cycle chalti hai. Is local workflow mein Redis/Celery ki requirement nahi hai. Worker PDF ko PyMuPDF se kholta hai, encrypted ya empty PDF reject karta hai, aur `MAX_PAGES` limit (default 300) check karta hai.

Har page par processing is order mein hoti hai:

1. **Page render:** PyMuPDF page ka image render karta hai. Longest render side `RENDER_MAX_PX` se bounded hoti hai (default 2600 px), taaki large scans memory aur OCR time ko bahut na badhayein.
2. **Native PDF text:** Pehle PDF ke embedded text aur uske block coordinates padhe jate hain. Agar text bahut kam ho ya font encoding se garbled ho, page ko reliable text nahi maana jata. Minimum threshold `NATIVE_MIN_CHARS` se configurable hai (default 24 alphanumeric characters).
3. **Secondary parser:** Native text usable na ho to `pdfplumber` se lines aur unke coordinates nikale jate hain.
4. **PaddleOCR fallback:** Dono text parsers se usable text na mile to rendered page PaddleOCR ko diya jata hai. OCR har recognized line ka text, confidence aur polygon coordinates deta hai. Default `PADDLEOCR_LANG=hi` Hindi ke saath English ke liye configured hai. Pehli OCR request par model files download ho sakti hain; model cache `PADDLE_PDX_CACHE_HOME` se set hota hai.
5. **Reading order aur image regions:** Coordinates rotated/displayed page ke top-left origin ke hisaab se PDF points mein normalize hote hain. Reading-order logic columns/whitespace gutters ke hisaab se blocks ko arrange karta hai. Page mein embedded image regions ko bhi image blocks ke roop mein attach kiya ja sakta hai, kyunki unmein ad ya text ho sakta hai.

System har page ka render, extracted full text, page width/height, rotation, render dimensions, language aur `native`/`ocr` extraction method save karta hai. Har content block ke saath bounding box aur, OCR se aane par, confidence save hoti hai. Viewer isi coordinate data se page par highlight draw karta hai. PDF point dimensions aur rendered pixel dimensions alag units hain; overlay banate waqt page/render width aur height ratios apply hote hain.

### 3. News aur advertisement classification

Extracted blocks ko groups mein classifier ko diya jata hai. Agar `.env` mein `AI_BASE_URL`, `AI_MODEL` aur `AI_API_KEY` configured hon, selected block text, bounding boxes aur zarurat par image-region crops multimodal chat-completions provider ko bheje ja sakte hain. Provider ka JSON versioned Pydantic contract se validate hota hai: source blocks exactly ek baar cover hone chahiye, aur advertiser/contact values source text mein honi chahiye. Provider unavailable ya invalid response ho to processing error job par record hota hai.

Cloud AI configured na ho to project deterministic offline keyword rules chalata hai. Ye development/manual review ke liye fallback hai; ise nuanced news understanding ke barabar nahi samajhna chahiye. Low-confidence records review queue mein jate hain. Review task par admin original page, text, highlight aur extraction confidence dekhkar verify/correct kar sakta hai.

Advertisement records page aur newspaper se linked hote hain. Ad bounding box se width, height, area aur page-share calculate hote hain; coordinates/dimensions PDF points par based hain. Crop, advertiser/company, headline, brand/product, offer, contact details aur source evidence store ho sakte hain. News records headline, category, summary, language, importance score/reason aur original paragraph blocks se linked hote hain.

**Product requirement note:** Current schema mein article categories `regular_news`, `important_news`, `editorial` aur `sponsored` jaise hain. National/international scope aur ad ki intended audience abhi dedicated fields nahi hain. Inhe README mein desired product information ke roop mein document kiya gaya hai, extracted/current database fields ke roop mein nahi.

### 4. Review, search aur export

Dashboard, history, page viewer aur advertisements/companies views FastAPI ko same-origin `/api/*` requests bhejte hain. Next.js rewrite in requests ko `BACKEND_URL` (default `http://127.0.0.1:8000`) par forward karta hai. Login ke baad HTTP-only session cookie organization membership ke saath har request par verify hoti hai.

Admin uncertain extraction ko page viewer mein verify karta hai. Reports endpoint newspaper IDs receive karke asynchronous export job banata hai. Worker Excel workbook mein overview, all news, important news, advertisements, company directory/history, page analysis aur review sheets banata hai. Workbook ke source links original page ya ad crop par wapas le jate hain.

## Main technical components

| Component                                  | Kaam                                                                            |
| ------------------------------------------ | ------------------------------------------------------------------------------- |
| Next.js (`frontend/`)                      | Admin UI, login, PDF upload, source-page viewer aur API proxy                   |
| FastAPI (`backend/app/api.py`)             | Auth, uploads, listing/search, page assets, review aur report endpoints         |
| SQLAlchemy + Alembic                       | Organization-scoped relational records, jobs aur schema migrations              |
| PyMuPDF + pdfplumber                       | PDF page rendering, native text/geometry extraction aur fallback parsing        |
| PaddleOCR + PaddlePaddle                   | Text image/scanned pages ke liye OCR fallback                                   |
| Local job runner (`backend/app/worker.py`) | Queue polling, page processing, scheduled source checks aur workbook generation |
| Local filesystem / optional S3             | Original PDFs, page renders, ad crops aur generated workbooks                   |
| Optional AI provider                       | Structured news/ad classification; absent ho to offline rules aur manual review |

Detailed configuration, endpoint flow, database relationships aur setup commands ke liye [backend/README.md](backend/README.md) dekhein.

## Admin panel workflow

1. **Upload** a newspaper PDF and enter its name, edition and publication date.
2. **Process** pages for text, page dimensions, page images and classified content blocks. Check the processing status and any page errors.
3. **Review ads first** in **Advertisements**: check advertiser/company, ad type, page placement, dimensions, page share, headline/text and confidence. Open **View page** to verify the highlighted source region and crop. Resolve company matches and send uncertain records for review.
4. **Review news** in the page viewer or news records: confirm national/international scope, headline and summary against the page text and correct uncertain classifications.
5. **Search and report** by newspaper, edition, date, page, category, advertiser/company or ad type, then export the selected newspapers to Excel.

### Suggested admin navigation

| Area                 | Purpose                                         | Key information                                                                      |
| -------------------- | ----------------------------------------------- | ------------------------------------------------------------------------------------ |
| Dashboard            | Monitor processing and review workload          | Newspapers processed, ads detected, companies, items needing review, recent uploads  |
| Upload & history     | Add PDFs and reopen processed editions          | Newspaper, edition, date, page count and processing status                           |
| Advertisements       | Main working area for the primary focus         | Advertiser, type, placement, ad width/height/area, page share, page link, confidence |
| News                 | Organize and verify the secondary focus         | Scope (national/international), headline, description, page and source text          |
| Page viewer & review | Verify extracted items against the PDF          | Page image, highlighted region, extracted text, confidence and review actions        |
| Companies            | Resolve advertiser identity and view ad history | Company, industry, location, contacts and linked ads                                 |
| Reports              | Export organized records                        | Selected newspapers and their page-linked news/ad data                               |

## Measurement and classification notes

- Newspaper page width and height come from PDF page geometry. Ad width and height are measured from its bounding box on that page; area is width × height. Page share is the ad area divided by page area. Store the unit and avoid mixing rendered pixels with PDF points.
- The viewer uses displayed-page PDF points with a top-left origin after page rotation. Scale coordinates by the render-to-page width and height ratios when drawing overlays.
- Always retain the newspaper ID, page ID and page number with each result. Page IDs are internal references; show a human-readable page number in admin screens and exports.
- National/international scope describes the story's geographic relevance, not the newspaper's origin or language. If evidence is insufficient, mark for review or leave unclassified.
- Audience, industry, ad type and article scope are different concepts. Keep them in separate fields/filters instead of combining them into one generic category.
- Show extraction confidence and provide a path to inspect the source. AI output should be reviewed when confidence is low, the ad boundary is unclear, or the classification is ambiguous.

## Technology overview

- **Frontend:** Next.js admin dashboard in `frontend/`.
- **Backend:** FastAPI API, SQLite by default (PostgreSQL optional), and Alembic migrations in `backend/`.
- **Processing:** The local API runs queued PDF extraction, OCR, analysis and exports in a background thread.
- **Assets:** Local filesystem storage by default for uploaded PDFs, page renders and ad crops.
- **AI classification:** Optional multimodal provider configured on the backend; without it, blocks can be routed to manual review.

## Run locally

1. Start the Python backend by following [backend/README.md](backend/README.md). Configure the AI provider there to enable automatic classification.
2. In `frontend/`, run `npm ci` and `npm run dev`. The frontend forwards API requests to `http://127.0.0.1:8000`; set `BACKEND_URL` in `frontend/.env.local` to use another backend.
3. Select **Log in**, enter your organization ID, email and password, then select **Upload PDF**. Use **My uploads** to reopen an edition and the dashboard's **Open page viewer** action to inspect its pages.

Run the frontend and backend in separate terminals. No Docker services are needed for local development. For backend setup, configuration, API endpoints, processing details and deployment notes, see [backend/README.md](backend/README.md).

## Project structure

```text
frontend/   Next.js pages, admin components and API client
backend/    FastAPI app, extraction/processing workers, schema, migrations and exports
```

The current admin interface includes dashboard, upload, history, page viewer and advertisement/company views. The news scope and advertiser audience fields described above are product focus requirements; the existing schema does not yet model them as dedicated fields.
