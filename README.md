# Newspaper admin dashboard

One Next.js screen for uploading a newspaper PDF and viewing its extracted categories. Expand a category to read its records. My uploads restores account-specific newspaper history after login. Select an edition to read its categories.

## Run locally

1. Start FastAPI, PostgreSQL and the processing worker using [the backend instructions](backend/README.md). Configure the AI provider there to enable automatic classification.
2. In the `frontend` folder run `npm ci` and `npm run dev`. Next.js forwards API requests to `http://127.0.0.1:8000`. Set `BACKEND_URL` in `.env.local` for a different backend.
3. Select **Log in**, enter your organization ID, email and password, then select **Upload PDF**. Open **My profile** for account details and logout.

Frontend pages and components live in `frontend/src/`. FastAPI, workers, migrations and Docker Compose live in `backend/`. Run frontend and backend commands in separate terminals.



