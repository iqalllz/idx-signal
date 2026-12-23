# The React page

The Today page as a React app. The other pages are still the Streamlit app in
`dashboard/`, and the links go there. Run these from the `idx-signal` folder.

Once, to install the packages:

```bash
npm ci --prefix web
```

Write the page's data file (needs the laptop warehouse, no token):

```bash
IDX_DASHBOARD_DB=data/warehouse.duckdb uv run python web/export_data.py web/public/today.json
```

Or with the newest data from MotherDuck, through the read-only share:

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run python web/export_data.py web/public/today.json
```

Open the page at http://127.0.0.1:5173 (only this computer can):

```bash
npm run dev --prefix web
```

Tests: `npm test --prefix web`. Types and build: `npm run build --prefix web`.

`web/public/today.json` names today's signals. This repository is public, so the file
is in `.gitignore`. A build copies it into `web/dist/`, so never publish that folder on
a site without a login.

The links to the other pages go to `http://localhost:8501`. To use the hosted app, put
`VITE_DASHBOARD_URL=<its address>` in `web/.env.local` (also ignored by git).

How it works, and interview questions: `docs/study/phase-7.md`.
