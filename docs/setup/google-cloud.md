# Google Cloud setup guide

You do these steps yourself, once. They create a small Google Cloud project, a
robot account with narrow permissions, and the GitHub settings that let the
daily workflow use it. Nothing here needs a code change. When you finish, tick
the checklist at the bottom and tell Claude "setup done"; Claude then runs the
first cloud load (Task 9).

**Rules for the whole guide**

- Run every command in your own terminal. Never paste a key, a token or the
  contents of `key.json` into a chat, an issue, a commit or a screenshot.
- Words in `<ANGLE_BRACKETS>` are placeholders: replace them with your own
  value (without the brackets).

## Words used here

- **Project**: Google Cloud's container for everything you create and pay for.
  It has a name and a unique **project id** (for example `idx-signal-12345`).
- **Billing account**: the payment profile a project is linked to. BigQuery
  will not run on a project without one, even if you stay inside the free
  allowance.
- **BigQuery**: Google's cloud SQL warehouse. It plays the role DuckDB plays on
  your laptop.
- **Service account**: a robot identity for a program (here, the GitHub
  workflow) instead of a person. It has an email-style name.
- **IAM role**: a named bundle of permissions ("IAM" is Google's permission
  system). You give the service account roles; it can do only what they allow.
- **Key file (`key.json`)**: a secret file that proves "I am this service
  account". Anyone holding it can act as the robot, so it is handled with care.
- **ADC (Application Default Credentials)**: the standard place Google's Python
  libraries look for credentials, so our code never touches a password or a key
  path. On your laptop ADC comes from `gcloud auth application-default login`.
  In GitHub Actions the auth step creates it from the key.

## 0. Install the tools

```
brew install --cask google-cloud-sdk    # the `gcloud` command
brew install gh                         # GitHub's command line, if you lack it
gcloud --version
gh auth status                          # if not logged in: gh auth login
```

- Why: `gcloud` talks to Google Cloud and `gh` talks to GitHub, so every step
  below is a copy-pasteable command rather than a click path.

Log in to Google (this opens your browser; you sign in there, never in the
terminal):

```
gcloud auth login
```

- Why: lets the `gcloud` command act as you, the owner, for the setup steps.

## 1. Create the project and link billing

Pick a project id: 6 to 30 characters, lowercase letters, digits and hyphens,
globally unique (so add some digits, such as `idx-signal-4821`).

```
gcloud projects create <PROJECT_ID> --name="idx-signal"
```

- Why: creates the empty container. If the id is taken, choose another.

Find your billing account id (a code like `0X0X0X-0X0X0X-0X0X0X`):

```
gcloud billing accounts list
```

- Why: the id is in the `ACCOUNT_ID` column. If the list is empty you have no
  billing account yet: open https://console.cloud.google.com/billing, create
  one (it needs a payment card, which is Google's standard anti-abuse check),
  and run the command again. Use the one whose `OPEN` column says `True`.

```
gcloud billing projects link <PROJECT_ID> --billing-account=<BILLING_ACCOUNT_ID>
```

- Why: attaches the payment profile so BigQuery can be switched on.

Make this project the default for later commands:

```
gcloud config set project <PROJECT_ID>
```

- Why: saves typing `--project` every time.

## 2. Turn on BigQuery and create the service account

```
gcloud services enable bigquery.googleapis.com
```

- Why: Google Cloud features are off until you enable them. This turns on the
  BigQuery API for your project.

```
gcloud iam service-accounts create idx-pipeline \
  --display-name="idx-signal daily pipeline"
```

- Why: creates the robot. Its full name will be
  `idx-pipeline@<PROJECT_ID>.iam.gserviceaccount.com`.

Give it exactly two roles, no more:

```
gcloud projects add-iam-policy-binding <PROJECT_ID> \
  --member="serviceAccount:idx-pipeline@<PROJECT_ID>.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataEditor"

gcloud projects add-iam-policy-binding <PROJECT_ID> \
  --member="serviceAccount:idx-pipeline@<PROJECT_ID>.iam.gserviceaccount.com" \
  --role="roles/bigquery.jobUser"
```

- Why `bigquery.dataEditor`: lets the robot create datasets and tables and read
  and write the data in them (the `raw`, `staging` and `marts` datasets).
- Why `bigquery.jobUser`: lets it run queries and load jobs. In BigQuery
  every query is a "job", and running jobs is a separate permission from
  touching data.
- Why only these: see the security note below.

## 3. Create the key and hand it to GitHub

You need to be inside the repository folder for the `gh` commands, and `gh`
must be logged in to the GitHub account that owns the repository.

```
gcloud iam service-accounts keys create key.json \
  --iam-account=idx-pipeline@<PROJECT_ID>.iam.gserviceaccount.com
```

- Why: writes the secret key to a file called `key.json` in the current folder.
  (`key.json` is already in `.gitignore` as a safety net, but do not rely on
  that.) **Do not open the file, paste it anywhere or move it.**

```
gh secret set GCP_SA_KEY < key.json
gh variable set GCP_PROJECT_ID --body <PROJECT_ID>
gh variable set BQ_LOCATION --body asia-southeast2
```

- Why `gh secret set GCP_SA_KEY < key.json`: stores the key as an encrypted
  repository **secret**. The `<` feeds the file straight into the command, so
  you never see or copy it. GitHub hides secret values, even from you, and
  masks them in logs.
- Why `gh variable set ...`: the project id and the BigQuery location are not
  secret, so they are plain repository **variables** that the workflow reads as
  `vars.GCP_PROJECT_ID` and `vars.BQ_LOCATION`. `asia-southeast2` is Jakarta, the
  region closest to you and to the IDX. It is also the default the code uses when `BQ_LOCATION` is not set, so laptop and workflow
  agree.

Then delete the key file:

```
rm key.json
```

- Why: GitHub now holds the only copy you need. A key file lying around is a
  leak waiting to happen. If you ever need a new key, create one and replace
  the secret (and delete the old key in the Google Cloud console under IAM &
  Admin, Service Accounts, Keys).

## 4. Laptop credentials (for the first load)

The one-off `idx cloud-bootstrap` runs on your laptop, as you, not as the robot:

```
gcloud auth application-default login
export GCP_PROJECT_ID=<PROJECT_ID>
```

- Why: the first command opens a browser and saves **ADC** for your own Google
  account (no key file involved), which both the BigQuery Python library and
  dbt pick up automatically. The second tells our code which project to use;
  it only lasts for that terminal window, so set it again in a new one.
- You do not have to run `idx cloud-bootstrap` yourself. Claude will do it
  in Task 9 once the checklist below is done, using these credentials. If you
  prefer, you can run it: `uv run idx cloud-bootstrap`.
- Your own account owns the project you created, so it has the permissions it
  needs; it does not need the two roles above.

## 5. Budget alert (USD 1)

In the Google Cloud console (https://console.cloud.google.com):

1. Open the menu, then **Billing**, and choose your billing account.
2. In the left menu click **Budgets & alerts**, then **Create budget**.
3. Name it `idx-signal`, keep "All projects" or pick `<PROJECT_ID>`, and set
   the amount to **USD 1**.
4. Keep the default alert thresholds (50%, 90%, 100%) and leave emails to
   billing admins on, then **Finish**.

**A budget alert only sends an email. It does not stop spending or switch
anything off.** Its job is to tell you early if something unexpected is being
charged. If you ever get one, look at the BigQuery usage and ask Claude.

## 6. Daily query limit (50 GB, a hard cap)

The budget alert above only warns you. This step sets a limit that BigQuery
actually enforces: once the project has processed 50 GB of queries in a day,
further queries fail until the next day instead of costing money.

In the Google Cloud console (https://console.cloud.google.com), with
`<PROJECT_ID>` selected at the top:

1. Open the menu, then **IAM & Admin**, then **Quotas & System Limits**.
2. In the filter box type `Query usage per day` and pick the row for the
   **BigQuery API** whose name is exactly "Query usage per day" (not the
   "per user" one).
3. Tick that row, click **Edit** (the pencil), and enter **50 GB** in the unit
   the box shows: `51200` if it says MiB, `0.05` if it says TiB.
4. Click **Done**, then **Submit request**. Lowering a limit is applied
   straight away; no approval is needed.

- Why 50 GB: the daily pipeline processes roughly 1 GB a day, and the first
  full cloud load a few GB, so normal runs never come near it. A runaway
  query (for example a bug that scans everything in a loop) is stopped after
  50 GB, which is still inside the monthly free query allowance.
- What it does not cover: loading data and storing it are not queries, so
  they are not counted here (they are free or tiny for this project anyway).
- If you ever hit it: the daily run fails with a "quota exceeded" error and
  works again the next day (the counter resets at midnight US Pacific time).
  You can raise the limit on the same screen.

## 7. Check the BigQuery free tier

Google gives BigQuery a monthly free allowance for storage and for query
processing. The exact figures change, so do not trust a number you read in a
doc (including this one): open Google's BigQuery pricing page
(https://cloud.google.com/bigquery/pricing, look for the "Free tier" section)
and confirm the current monthly amounts of free storage and free query
processing.

For comparison, this project holds roughly one million price rows, a small
table by BigQuery standards, so it is expected to sit well inside the
allowance. Confirm that against the page, and
look at the BigQuery usage screen in the console now and then.

## Security note

- **Never commit or paste the key.** It is a password for the robot. If you
  think it leaked (committed, pasted, screenshotted), delete it right away in
  the console (IAM & Admin, Service Accounts, `idx-pipeline`, Keys, delete),
  make a new one and replace the GitHub secret. The repo's `.gitignore` blocks
  `key.json`, `*-key.json` and `gcp-*.json` as a safety net only.
- **The roles are deliberately narrow.** The robot can run BigQuery jobs and
  edit BigQuery data in this one project. It cannot touch billing, other
  Google services, other projects or IAM itself. If the key leaks, the damage
  is limited to this project's BigQuery data (which can be rebuilt from the raw
  files on your laptop and from Yahoo). That is "least privilege": give a
  robot only what its job needs.
- **The workflow token is read-only too.** `daily.yml` and `ci.yml` set
  `permissions: contents: read`, so the workflow can read the repository but
  not change it.
- **Upgrade path: Workload Identity Federation.** Key files are the weak spot
  because they live until someone deletes them. Workload Identity Federation
  lets GitHub prove its identity to Google directly, in exchange for a
  short-lived token, so no key exists at all. It takes more setup, so we use a
  key for now; the only workflow change later would be the auth step.
- CI (`ci.yml`) needs no secret at all: the tests use fake BigQuery and Yahoo
  clients and never reach Google Cloud.

## Checklist: tick before telling Claude "setup done"

- [ ] `gcloud billing projects link` succeeded (`gcloud billing projects describe <PROJECT_ID>` shows `billingEnabled: true`).
- [ ] BigQuery API enabled (`gcloud services list --enabled | grep bigquery`).
- [ ] Service account `idx-pipeline@<PROJECT_ID>.iam.gserviceaccount.com` exists with exactly the two roles.
- [ ] `gh secret list` shows `GCP_SA_KEY`; `gh variable list` shows `GCP_PROJECT_ID` and `BQ_LOCATION`.
- [ ] `key.json` has been deleted (`ls key.json` says no such file) and never pasted anywhere.
- [ ] `gcloud auth application-default login` done on the laptop.
- [ ] USD 1 budget alert created.
- [ ] BigQuery "Query usage per day" limit set to 50 GB.
- [ ] Free-tier figures confirmed on Google's pricing page.
- [ ] GitHub email notifications for Actions are on (GitHub, Settings, Notifications, "Actions"), so you hear about failed daily runs.
- [ ] You know your `<PROJECT_ID>` to tell Claude (the id is not secret; the key is).
