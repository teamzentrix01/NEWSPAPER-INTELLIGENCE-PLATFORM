# Newspaper Intelligence Platform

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

## Admin panel workflow

1. **Upload** a newspaper PDF and enter its name, edition and publication date.
2. **Process** pages for text, page dimensions, page images and classified content blocks. Check the processing status and any page errors.
3. **Review ads first** in **Advertisements**: check advertiser/company, ad type, page placement, dimensions, page share, headline/text and confidence. Open **View page** to verify the highlighted source region and crop. Resolve company matches and send uncertain records for review.
4. **Review news** in the page viewer or news records: confirm national/international scope, headline and summary against the page text and correct uncertain classifications.
5. **Search and report** by newspaper, edition, date, page, category, advertiser/company or ad type, then export the selected newspapers to Excel.

### Suggested admin navigation

| Area | Purpose | Key information |
| --- | --- | --- |
| Dashboard | Monitor processing and review workload | Newspapers processed, ads detected, companies, items needing review, recent uploads |
| Upload & history | Add PDFs and reopen processed editions | Newspaper, edition, date, page count and processing status |
| Advertisements | Main working area for the primary focus | Advertiser, type, placement, ad width/height/area, page share, page link, confidence |
| News | Organize and verify the secondary focus | Scope (national/international), headline, description, page and source text |
| Page viewer & review | Verify extracted items against the PDF | Page image, highlighted region, extracted text, confidence and review actions |
| Companies | Resolve advertiser identity and view ad history | Company, industry, location, contacts and linked ads |
| Reports | Export organized records | Selected newspapers and their page-linked news/ad data |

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
