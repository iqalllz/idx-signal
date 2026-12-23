# The website in React

All five pages (Today, Stocks, Strategies, Portfolio, Live) as one React site, with a
stock search on every page. The Streamlit app in `dashboard/` still works and has the
same pages. Run these from the `idx-signal` folder.

Once, to install the packages:

```bash
npm ci --prefix web
```

Write the data files (needs the laptop warehouse, no token):

```bash
IDX_DASHBOARD_DB=data/warehouse.duckdb uv run python web/export_data.py web/public/data
```

Or with the newest data from MotherDuck. This first copies the tables it needs, so it
takes about a minute:

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run python web/export_data.py web/public/data
```

Open the site at http://127.0.0.1:5173 (only this computer can):

```bash
npm run dev --prefix web
```

Tests: `npm test --prefix web`. Types and build: `npm run build --prefix web`.

`web/public/data/` names today's signals. This repository is public, so the folder is in
`.gitignore`. A build copies it into `web/dist/`, so never publish that folder on a site
without a login.

Online it runs on Cloudflare, behind a login. `worker/index.ts` checks that login for
every file, `wrangler.jsonc` holds the settings, and `.github/workflows/publish-site.yml`
uploads it. Setting it up, once: `docs/setup/website.md`.

How it works, and interview questions: `docs/study/phase-7.md`.
