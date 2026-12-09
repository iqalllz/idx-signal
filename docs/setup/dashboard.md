# Dashboard setup guide

You do these steps yourself, once. They publish the phone dashboard: a private
Streamlit app that reads your data through a **read-only MotherDuck share**.
The app logs in as a separate **service account** that can read the share and
nothing else, so even a leaked app token cannot change or delete your data.

**Where each command goes.** Every command in a grey box below is typed or
pasted into the **Terminal app** on your Mac (not into Telegram, GitHub, a
browser, or a chat), in a window opened **inside the `idx-signal` folder**.
Text in `<ANGLE_BRACKETS>` is a placeholder: replace it, without the brackets.

**Rules for the whole guide**

- A token is a password. Never paste one into a chat, an issue, a file, a
  commit, a screenshot or a Telegram group. Each token below has exactly one
  place it is pasted, named in the step.
- This guide assumes `docs/setup/motherduck.md` and `docs/setup/telegram.md`
  are done: `gh` is logged in, your owner MotherDuck token is in the Keychain
  (service `idx-signal-motherduck`), and the data has been loaded to MotherDuck.

## Words used here

- **Share**: a read-only copy-on-demand view of one of your databases. Ours is
  **restricted** (only people you grant can attach it), **hidden** (not
  listed anywhere) and **automatic** (new data appears by itself, within
  about 5 minutes of each evening's job).
- **Service account**: a MotherDuck login for a program, not a person. The
  free Lite plan includes two.
- **Share URL**: looks like `md:_share/idx_signal/...`. It is not a password
  (without the token and the grant, attaching it fails), but keep it out of
  the repo and chats anyway.
- **Streamlit Community Cloud**: free hosting for the app, linked to your
  GitHub repository.

## 1. Create the service account and its token

1. In MotherDuck (https://app.motherduck.com): **Settings**, then **Service
   Accounts**, then **Create service account**. Username: `idx_dashboard`
   (letters, digits and underscores only). Click **Create service account**.
2. Click the account's username, then **Create token**. Name it
   `idx-signal-dashboard`. Choose **Read/Write**, not "Read Scaling": a Read
   Scaling token cannot attach a share, which is the first thing the app does
   (tested 2026-12-09: it fails with `PermissionException`). Read/Write is
   still safe here: the share is read-only for this account, and step 3
   proves the account cannot write to `idx_signal`. Leave "expire" off. The
   token is shown only once, so **leave this dialog open, do not copy it
   yet.**

   If you ever delete and re-create this service account, run step 2 again:
   the grant belongs to the old account and disappears with it.
3. In the **Terminal app**, inside the `idx-signal` folder, run:

   ```bash
   read -rs "T?Paste dashboard token: " && printf 'add-generic-password -U -a %s -s idx-signal-dashboard-token -w %s\n' "$USER" "$T" | security -i >/dev/null && unset T && pbcopy < /dev/null && echo && echo saved
   ```

4. **Only after the prompt `Paste dashboard token:` appears in the Terminal**,
   click the token's copy button in MotherDuck, click the Terminal window,
   press Cmd+V, then Enter. Nothing shows while you paste; that is intended.
   It prints `saved` and empties the clipboard.

   If you see `Paste dashboard token:` again or `saved` does not appear, run
   step 3 again. Why this method: see step 2 of `docs/setup/motherduck.md`.

## 2. Create the share (with your owner token)

In the **Terminal app**, inside the `idx-signal` folder:

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx dashboard-share --grantee idx_dashboard
```

Expected: **one line**, `md:_share/idx_signal/<long id>`. That is the share
URL. Copy it (select the line, Cmd+C) and keep it handy for steps 3 and 4.
Running the command again is safe.

If it prints `Creating the share failed (<SomeError>)`, **write down the
error name and share it with Claude in the chat**; do not retry in a loop. ("Restricted" shares and `GRANT` on a Lite plan are documented but have
not been tried on a real Lite account yet; your result is the first test.)

## 3. Check what the app token can do

In the **Terminal app** (replace `<SHARE_URL>` with the line from step 2;
keep the quotes):

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-dashboard-token -w)" uv run idx dashboard-check --share-url '<SHARE_URL>'
```

Replace the whole `<SHARE_URL>` text, including the `<` and `>`.

Expected:

```
Can read: yes
Latest price date: <a recent trading day>
Latest digest date: <the last digest day, or none>
Write blocked: yes
```

The command exits with an error unless `Can read: yes` **and** `Write blocked:
yes`. If `Write blocked: no`, the app identity is too powerful: do not go on;
note what happened and share it with Claude in the chat. If `Can read: no` it prints the error class name; share that name with Claude in the chat.
A `Latest price date` more than a few days old means the daily job is behind,
not that the share is wrong.

## 4. Deploy on Streamlit Community Cloud (private)

1. Open https://share.streamlit.io and sign in with **GitHub**. Allow it to
   read your repository when asked (it needs this to find the app; the repo
   is private, so the app is private too).
2. **Create app**, "Deploy a public app from GitHub" flow (the name is
   misleading: privacy is set below). Repository: your `idx-signal`.
   **Branch: `main`.** Main file path: `dashboard/app.py`.
   > **For the first test only:** deploy branch `phase-5b-dashboard`
   > (the dashboard is not on `main` yet). After the merge, change the branch
   > to `main` in the app's settings.
3. Open **Advanced settings**: **Python version 3.13**.
4. In the **Secrets** box you paste TOML (a tiny settings format). It has
   exactly two lines. First type this skeleton into the box, with the share URL
   from step 2 (a normal copy-paste, it is not a password) and leave the token
   as the word `PASTE_TOKEN_HERE` for now:

   ```toml
   motherduck_token = "PASTE_TOKEN_HERE"
   share_url = "md:_share/idx_signal/<id from step 2>"
   ```

5. Now the token. **This is the one place a token is pasted into a web
   form.** It is acceptable because Streamlit stores secrets encrypted and
   this token is the read-only identity from step 1 (it cannot change your
   data; you can delete it in MotherDuck any time). Do it in this order:

   1. In the **Terminal app** run:
      ```bash
      security find-generic-password -s idx-signal-dashboard-token -w | pbcopy
      ```
      It prints nothing; the token is now on the clipboard.
   2. In the Streamlit box, select the word `PASTE_TOKEN_HERE` (only the word,
      keep both quotes) and press Cmd+V.
   3. Straight away, back in the **Terminal app**, clear the clipboard:
      ```bash
      pbcopy < /dev/null
      ```
   4. Check the first line still reads `motherduck_token = "eyJ..."` (a long
      text between quotes), with nothing else on that line. Do not take a
      screenshot of this box.
6. Click **Deploy**. The first build takes a few minutes.
7. When it is up: app menu (three dots), **Settings**, **Sharing**. Choose
   **Only specific people can view this app** (private). Without this the app
   is open to anyone with the link.
8. If you see **"Cannot reach the data"** on the page, see Troubleshooting.

## 5. Invite viewers

In the app's **Settings**, **Sharing**, add each viewer's **email address**
(the one they use for Google or GitHub sign-in). They get an email; the first
visit asks them to sign in with that account. Remove people there too.

## 6. Tell the digest where the app lives

Copy the app's address from the browser (like
`https://<name>.streamlit.app`, no trailing text), then in the **Terminal app**:

```bash
gh variable set DASHBOARD_URL --body '<APP_URL>'
```

A repository **variable** (not a secret) is right here: it is only an address.
From the next digest, each stock line gets a link. Check with
`gh variable list`.

## 7. Phone checklist (do this on your phone, then fill in the results)

Do it **signed out first**: open the app once in a private/incognito tab and
sign out, or use a viewer who has never opened it. Write what happens after
each line.

- [ ] A. In Telegram, tap a stock link from a digest while signed out
      (until the next digest, tap the app address in the group, then add
      `/stock?ticker=<TICKER>` yourself). Result: ______________________
- [ ] B. Does Google sign-in work **inside Telegram's built-in browser**?
      Result: ______________________
- [ ] C. After signing in there, are you on the **stock page** you tapped, or
      on Today? Result: ______________________
- [ ] D. Open the app in **Safari or Chrome** (menu in Telegram, "Open in
      browser"), sign in with Google. Result: ______________________
- [ ] E. Back in Telegram, tap the stock link again. Does it open the stock
      page directly now? Result: ______________________
- [ ] F. Does Today load in about 3 seconds once warm?
      Result: ______________________
- [ ] G. Can you read every table without sideways scrolling?
      Result: ______________________

If A to D fail in Telegram's browser, the fallback is: sign in once in
Safari/Chrome (or via the invitation email link), and set Telegram to open
links in your normal browser (Telegram, Settings, Data and Storage,
or "Open links in" / "In-app browser" off; the name varies by version).
Report what you see: the checklist is the evidence.

## 8. Usage: free compute

The free Lite plan gives the **whole organisation** 10 compute-unit hours of
"Pulse" compute per month (MotherDuck pricing page,
https://motherduck.com/product/pricing/; check it, limits change), shared by the daily job, the monthly backtest and the dashboard. Watch it:

1. In MotherDuck: **Settings**, then the **billing / usage** screen (the
   exact name varies; look for "Usage" or "Billing"). Write down the compute
   hours used so far this month: ______
2. Look again after a week of normal use and write down the difference:
   ______. A few viewers a day should cost only a small share. If it looks
   large, share it with Claude in the chat before inviting more people.

Also remember: Community Cloud **puts idle apps to sleep**. The first visit
after a quiet period shows "This app is asleep" with a **Wake up** button, then
takes a minute. That is normal, not broken.

## Troubleshooting

- **"This app is asleep" / "Zzzz"**: tap **Yes, get this app back up**; wait a
  minute.
- **"Cannot reach the data"** (shown by the app): the secrets are wrong or
  the share cannot be attached. Redo step 3 in the Terminal; if it passes
  there, re-paste the two secrets (app Settings, Secrets) and **Reboot app**.
  The page never shows the real error (it could contain secrets).
- **Sign-in loops or a blank page in Telegram**: Telegram's in-app browser
  often blocks Google sign-in. Open the link in **Safari or Chrome** (menu,
  "Open in browser"), sign in there once, then try the Telegram link again.
- **"You do not have access to this app"**: your email is not on the
  Sharing list (step 5), or you signed in with a different account.
- **Data looks a day old**: the share updates within about 5 minutes of the
  evening job; the app caches queries for up to 6 hours. Wait, or **Reboot
  app** in its settings.
- **Replace the token**: create a new token (step 1), store it again (step 1.3
  to 1.4, `-U` overwrites), re-run step 3, paste into Streamlit secrets (step
  4.5), then delete the old token in MotherDuck.

## Checklist

- [ ] Service account `idx_dashboard` and its token; token in the Keychain (1)
- [ ] `idx dashboard-share` printed a share URL (2)
- [ ] `idx dashboard-check`: `Can read: yes`, `Write blocked: yes` (3)
- [ ] App deployed, secrets set, clipboard cleared, app **private** (4)
- [ ] Viewers invited (5)
- [ ] `DASHBOARD_URL` variable set (6)
- [ ] Phone checklist filled in (7)
- [ ] Compute usage noted (8)
