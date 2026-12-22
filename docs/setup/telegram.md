# Telegram setup guide

You do these steps yourself, once. They create a Telegram bot, put it in a
private group, and store its two secrets (the bot token and the group's chat
id) in two places: GitHub secrets for the daily workflow, and your laptop's
Keychain for one-off commands. Nothing here needs a code change. When you
finish, tick the checklist at the bottom. The last steps start the signals
(step 7).

**Order, relative to merging the phase 5a branch into `main`**

1. Do steps 1 to 6 **before** merging. Once the branch is on `main`, the
   daily workflow runs `idx signals` and `idx alert` every weekday evening.
   Without the secrets, the first trading evening fails, and the alert
   cannot reach you either (weekends and holidays stay quiet: secrets are
   only read when a digest is actually sent).
2. Do step 7 (the bootstrap) right before the merge, or on the same day.
3. Merge. The first digest arrives on the evening after the next trading
   day (see "What to expect" in step 7).

Why the timing of step 7 matters: the first run sends one digest for
**every trading day after the snapshot's date**, oldest first, each marked
LATE except the newest. The snapshot's date is the last price day of the
stored backtest, which can be weeks old. Step 7 says how to check the date
and how to reset it while no digest has been sent yet.

**Rules for the whole guide**

- Run every command in your own terminal (zsh, the macOS default), inside the
  `idx-signal` folder. The bot token is a password for your bot: never put it
  on a command line, and never paste it into a chat, an issue, a file, a
  commit or a screenshot. The one place you paste it is the hidden prompt in
  step 3, which shows nothing on screen.
- Words in `<ANGLE_BRACKETS>` are placeholders: replace them with your own
  value (without the brackets).
- This guide assumes `docs/setup/motherduck.md` is done: `gh` is logged in and
  the MotherDuck token is in your Keychain.

## Words used here

- **Bot**: a Telegram account run by a program. Ours only sends messages.
- **@BotFather**: Telegram's own bot for creating bots. Only the official one
  has a blue verified tick; check it.
- **Bot token**: a string like `1234567890:AAH...` (about 46 characters) that
  proves "I am this bot". Anyone holding it can send messages as your bot and
  read what is sent to it. It is handled like the MotherDuck token.
- **Chat id**: the number Telegram uses for one chat. A group's id is
  negative, like `-1001234567890`. It is not a password, but it says where
  the digest goes, so it also stays out of the repo.
- **Keychain**, **GitHub secret**: as in `docs/setup/motherduck.md`.

## 1. Create the bot with @BotFather

1. In Telegram, search for **@BotFather** (blue tick) and open the chat.
2. Send `/newbot`. It asks for a display name (anything, for example
   `IDX signals`), then a username that must end in `bot` (for example
   `my_idx_signals_bot`; it must be unused).
3. BotFather replies with a long message that contains the **token**. **Leave
   this chat open and do not copy it yet** (step 3 does that).

## 2. Create the private group and add the bot

1. In Telegram: New Group. Add your friends if you want them to receive the
   digest. Name it, for example, `IDX signals`. A new group is private: only
   people you add or invite can see it.
2. Open the group, then its name, then Add Member, and add your bot by its
   username.
3. **Send one message** in the group (any text, for example `hello`). Step 4
   needs it: Telegram only tells the program about a group once something
   happened in it.

Telegram keeps this news (the "updates") for only 24 hours. If you come back
to step 4 later, send another message first.

## 3. Store the token in your Keychain

1. Open a terminal inside the `idx-signal` folder. Copy this command from the
   guide and run it (it is the same method as for the MotherDuck token):

   ```bash
   read -rs "T?Paste Telegram bot token: " && printf 'add-generic-password -U -a %s -s idx-signal-telegram-token -w %s\n' "$USER" "$T" | security -i >/dev/null && unset T && pbcopy < /dev/null && echo && echo saved
   ```

2. **Only after the prompt `Paste Telegram bot token:` appears**, copy the
   token from the BotFather chat (select only the token, nothing else), press
   Cmd+V in the terminal, then Enter. Nothing shows while you paste; that is
   intended. It prints `saved`, and the clipboard is emptied for you.

Why this method again: `read -rs` is a hidden prompt of your shell, and
`security -i` reads its commands from standard input, so the token is never on
a command line where other programs could list it. (The 128-character limit
of `security ... -w` with no value, explained in the MotherDuck guide, would
not bite here, since a bot token is about 46 characters. We use the same
method anyway, so there is one habit to remember.) `-U` updates the item if it
exists, so you can rerun this when you replace the token.

Check the shape without showing it:

```bash
security find-generic-password -s idx-signal-telegram-token -w | awk -F: '{print length($0), NF}'
```

Expected: a length around `46` and `2` (the number, a colon, the secret part).
If `2` is missing, something other than a token was stored: repeat step 3.

## 4. Find the chat id and store it

This command reads the token from the Keychain, asks Telegram which chats
the bot has heard about, and prints **only the id and title of group chats**.
It never prints the token or any message text. Run it as it is:

```bash
uv run python - <<'PY'
import subprocess
import requests

token = subprocess.run(
    ["security", "find-generic-password", "-s", "idx-signal-telegram-token", "-w"],
    capture_output=True,
    text=True,
    check=True,
).stdout.strip()
try:
    reply = requests.get(
        f"https://api.telegram.org/bot{token}/getUpdates", timeout=20
    ).json()
except Exception as error:
    # Never print the error itself: requests puts the URL (with the token) in it.
    raise SystemExit(f"Request failed ({type(error).__name__})")
if reply.get("ok") is False:
    raise SystemExit("Telegram rejected the token (check step 3).")
chats = {}
for update in reply.get("result", []):
    for key in ("message", "my_chat_member", "channel_post"):
        chat = (update.get(key) or {}).get("chat") or {}
        if chat.get("type") in ("group", "supergroup"):
            chats[chat["id"]] = chat.get("title", "")
if not chats:
    print("No group found: add the bot to the group, send a message, run again.")
for chat_id, title in chats.items():
    print(chat_id, title)
PY
```

Expected: one line such as `-1001234567890 IDX signals`. If you see the
"No group found" line, check that the bot is in the group and that you sent a
message after adding it (step 2), then run it again. "Telegram rejected the
token" means the stored token is wrong: redo step 3. If it lists several
groups, take the one with your group's title.

Now store the id. It is not secret like the token, so a plain command is fine
(replace the placeholder, keep the minus sign):

```bash
security add-generic-password -U -a "$USER" -s idx-signal-telegram-chat -w '<CHAT_ID>'
```

Check that it is there (this prints the id, which is fine):

```bash
security find-generic-password -s idx-signal-telegram-chat -w
```

## 5. Set the GitHub secrets from the Keychain

```bash
security find-generic-password -s idx-signal-telegram-token -w | gh secret set TELEGRAM_BOT_TOKEN
security find-generic-password -s idx-signal-telegram-chat -w | gh secret set TELEGRAM_CHAT_ID
```

`gh secret set NAME` with no `--body` reads the value from standard input (the
`gh` documentation says so), so the value goes from Keychain to GitHub
without touching a command line or the clipboard. Each command prints a line
like "Set Actions secret TELEGRAM_BOT_TOKEN". `gh secret list` shows the
names (it can never show values).

## 6. Test the alert

This sends a deliberately fake failure message, to prove the bot can reach the
group. It uses the real `idx alert` command:

```bash
TELEGRAM_BOT_TOKEN="$(security find-generic-password -s idx-signal-telegram-token -w)" \
TELEGRAM_CHAT_ID="$(security find-generic-password -s idx-signal-telegram-chat -w)" \
uv run idx alert --reason "setup test"
```

Expected: the terminal prints `Alert sent.` and the group receives
"Daily job failed: setup test. Today's digest may be missing or incomplete.
See the GitHub run." This is only a test: nothing failed. The values are set
for this one command only and never stay in your shell. Do not `export` them.

If the terminal prints `Alert not sent: ...`, the reason is printed without
the token. "rejected ... (HTTP 400)" usually means a wrong chat id; "(HTTP
401)" or "(HTTP 404)" means a wrong token. Redo step 3 or 4.

## 7. Bootstrap the signals (once)

The signals only fire for strategy x stock pairs that earned the right to in
the last backtest. The bootstrap copies that backtest's result into a
"snapshot" (what was in force on the backtest's last data day), so the daily
job has something to read:

```bash
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx signals-snapshot --target prod
```

It prints `Snapshot for <date>: <n> pairs.` The date is the last day of price
data in that backtest.

**Check the date first.** If that date is more than a few trading days
ago (the stored backtest is old), the first run will send a long series of
LATE digests, one per trading day since. To start from fresher data
instead, while **no digest has been sent yet**:

1. Run a fresh backtest on prod: Actions tab -> "Monthly backtest" -> "Run
   workflow", or locally
   `MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx backtest --target prod`
   (a few minutes). Its stored results now end on the latest price day.
2. Drop the older snapshot(s) and build one from that backtest:

   ```bash
   MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx signals-snapshot --target prod --replace-unused
   ```

   It prints `Snapshot for <date>: <n> pairs.` with the new date.

`--replace-unused` deletes every stored snapshot and writes the one from the
stored backtest, in one transaction. It refuses (exit 1, nothing changed)
as soon as any digest exists: from then on the snapshots are the record of
what the digests knew, and they stay.

**What to expect.** Signals start on the first trading day after that date.
The first digest arrives in the evening of the daily run that follows that
trading day. The run is scheduled for 18:17 Jakarta time, with retries at
19:47, 21:23 and 05:41, but GitHub can start runs many hours late, so the
digest may arrive the next morning. You get each digest once, however many
runs start. On the first
evening only, the run says "first digest comes after the next trading day"
and sends nothing; that is correct. If several trading days have already
passed since the backtest's last data day, the first run sends one digest per
missed day, oldest first, all but the newest marked **LATE (for <date>)**;
that is the catch-up working, not a bug.

The daily workflow (`.github/workflows/daily.yml`) must be on the default
branch (`main`) before it runs by itself or from "Run workflow".

## Preview locally (sends nothing)

```bash
uv run idx signals --target dev
```

On `dev` this **prints** the digest(s) instead of sending them, and still
rebuilds the local `signals.*` tables. It needs the local warehouse from
`idx backtest --target dev` and a snapshot (`uv run idx signals-snapshot
--target dev`). `--date YYYY-MM-DD` runs it as on the evening of that day.

To send a stored digest again (for example the group was muted and missed
it):

```bash
TELEGRAM_BOT_TOKEN="$(security find-generic-password -s idx-signal-telegram-token -w)" \
TELEGRAM_CHAT_ID="$(security find-generic-password -s idx-signal-telegram-chat -w)" \
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" \
uv run idx signals --target prod --resend --date 2026-12-08
```

`--resend` sends the text stored for that day exactly as it was; it does not
recompute anything. Without `--send` on `dev` it prints the stored text.

## Troubleshooting

- **The alert says "signal step".** The digest step failed. Open the failed
  run on the GitHub Actions tab and read the "Send signals" step log. It shows
  a short reason without tickers or tokens (for example "no prices for
  <date>" or "Telegram rejected message 1 of 2 (HTTP 400)").
- **The alert says "job timed out or was cancelled".** The job ran past its
  45-minute limit (or someone cancelled it). Open the run to see which step
  was running; the digest may or may not have gone out.
- **The alert says "price update or data checks".** The earlier daily step
  failed; see `docs/study/phase-3.md`. No digest was attempted.
- **The alert says "trial tracking".** The digest is fine. The last step, which
  silently follows the rules on trial, failed or was cut off. The next evening's
  run catches up by itself; if it fails twice in a row, read the "Track rules on
  trial" step log.
- **No message at all (no digest, no alert) on a trading evening.** Check that
  `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` exist (`gh secret list`), that
  the bot is still in the group, and that the run happened (Actions tab). If
  Telegram itself is unreachable, the alert cannot arrive either, but the run
  still fails and GitHub emails you. Weekends and IDX holidays send nothing on
  purpose; the run summary says so.

  If the Actions tab shows **no run at all** for that evening, GitHub skipped
  it (it did on 9 and 10 December 2026). There is no alert then, because the
  alert is part of the run. Start one yourself, before 09:00 if you want to act
  on the entries at the open: `gh workflow run daily.yml`.
- **Several "Daily job failed" alerts in one night.** Each start time that
  fails sends its own alert. If a later retry works, the digest follows and
  there is nothing left to do.
- **"Signals: no digest yet (prices for <date> are not in yet ...)" in the run
  summary.** Not an error: the run started before Yahoo had finished the day
  (common between midnight and 05:00). It sends nothing and no alert; a later
  run sends the digest. If the prices are still missing at 07:00 the next
  morning, the next run fails with "no prices for <date>" and the alert fires.
  No run after 07:00 means no alert either: then start one yourself with
  `gh workflow run daily.yml`.
- **The digest arrives in the night or the next morning.** GitHub starts
  scheduled runs when it has room, sometimes many hours late. Until 17:00
  Jakarta time a run still works for the evening before, so the digest is the
  right one and is not marked LATE. If the run starts after the next market
  open (09:00), each new entry says "entry open already passed".
- **The evening run failed.** Re-run it when you like (Actions tab -> "Daily
  pipeline" -> "Run workflow", or `gh workflow run daily.yml`). It loads the
  prices that are missing and sends every digest not sent yet, oldest first;
  all but the newest are marked LATE. Before 17:00 Jakarta time it covers the
  previous trading day, from 17:00 on the day itself. Or do nothing: the next
  scheduled run does the same.
- **The signal step says "no prices for <date>; latest is <date>".** The
  first date is the trading day the run had to cover, and its prices are not in
  MotherDuck. Either Yahoo had not published them yet (re-run an hour or two
  later) or IDX was closed and the holiday list does not know it (see "A
  holiday was treated as a failure" below). Nothing is lost: the next run with
  prices sends the missing digests.
- **Telegram rejected the messages with HTTP 400 after working before.** A
  group that Telegram upgrades to a "supergroup" (it can happen when you
  change some group settings, or as it grows) gets a **new chat id**, and
  the old one stops working. Redo steps 4 and 5 to store the new id.
- **The same digest arrived twice.** The run sends first and records it second:
  if the record fails after Telegram accepted the message, the next run sends
  that day again. A duplicate is the chosen failure; a recorded digest nobody
  got would be worse. Nothing to fix.
- **A holiday was treated as a failure.** The holiday list
  (`seeds/idx_holidays.csv`) covers 2026 and 2027 only; add dates from IDX's
  yearly announcement when it is published.

## Security notes

- The bot token sits inside the web address of every Telegram request. If
  logging is turned to DEBUG level, the HTTP library (urllib3) prints that
  address, token included. **Never enable DEBUG logging in the workflow** or
  in a command that has the token set. The code itself never logs the token
  or the address, and Telegram error messages carry only the error's class
  name.
- If the token may have leaked, send `/revoke` to @BotFather, pick the bot to
  get a new token, then repeat steps 3 and 5.
- The group's content is the only place signals appear. The repository's
  GitHub logs and run summaries show counts only, never tickers.

## Checklist

Tick each line.

- [ ] The bot exists and is a member of your private group.
- [ ] `security find-generic-password -s idx-signal-telegram-token >/dev/null && echo ok`
      prints `ok`, and the check in step 3 printed about `46 2`.
- [ ] `security find-generic-password -s idx-signal-telegram-chat >/dev/null && echo ok`
      prints `ok`.
- [ ] `gh secret list` shows `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
- [ ] The step 6 test message arrived in the group.
- [ ] `idx signals-snapshot --target prod` printed `Snapshot for <date>: <n>
      pairs.`
