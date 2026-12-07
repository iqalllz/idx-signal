# MotherDuck setup guide

You do these steps yourself, once. They create a free MotherDuck account (the
cloud home of the production data) and put its access token in two places: a
GitHub secret for the daily workflow, and your laptop's Keychain for one-off
commands. Nothing here needs a code change. When you finish, tick the checklist
at the bottom and tell Claude "setup done"; Claude then runs the first cloud
load.

**Rules for the whole guide**

- Run every command in your own terminal. Never type the token on a command
  line, and never paste it into a chat, an issue, a file, a commit or a
  screenshot. The steps below move it with the clipboard so you never see or
  type it.
- Words in `<ANGLE_BRACKETS>` are placeholders: replace them with your own
  value (without the brackets).

## Words used here

- **MotherDuck**: DuckDB (the database you already use on your laptop) running
  as a cloud service. Same SQL, same dbt project; the data lives on their
  servers instead of in a file.
- **Lite plan**: MotherDuck's free plan. It needs no payment card.
- **Access token**: a long secret string (a JWT, a few hundred characters)
  that proves "I am this MotherDuck account". Anyone holding it has full access
  to the account, so it is handled with care.
- **GitHub secret**: an encrypted value stored in your repository settings.
  The workflow can read it; nobody can read it back, not even you.
- **Keychain**: the macOS password store. The `security` command reads and
  writes it from the terminal.
- **Clipboard**: what you last copied. `pbpaste` prints it and `pbcopy` fills
  it. We use them so the token travels from the MotherDuck page to its two
  destinations without being typed.

## 1. Create the account (free, no card)

1. Go to https://motherduck.com and sign up.
2. Stay on the free **Lite** plan. **Do not add a payment card.** Without a
   card MotherDuck cannot bill you: if you ever pass a free limit, it slows
   (throttles) your queries instead of charging.

## 2. Create an access token

In MotherDuck: Settings, Access Tokens, **Create token**. Choose type
**Read/Write** and name it `idx-signal-github`. Click the copy button once.
The token is shown only now, so do not leave the page or copy anything else
until steps 3 and 4 are done.

## 3. Store it as a GitHub secret

With the token still on your clipboard, open a terminal **inside the
`idx-signal` folder** (or add `--repo <OWNER>/idx-signal` to the command) and
run:

```
pbpaste | gh secret set MOTHERDUCK_TOKEN
```

`gh` reads the value from the pipe, so nothing is echoed and nothing is typed.
It prints a line like "Set Actions secret MOTHERDUCK_TOKEN".

## 4. Store it in your laptop Keychain

The token is still on the clipboard. Run:

```
security add-generic-password -U -a "$USER" -s idx-signal-motherduck -w "$(pbpaste)"
```

`-U` updates the item if it already exists, so you can re-run this after
replacing the token.

## 5. Clear the clipboard and check

```
pbcopy < /dev/null
security find-generic-password -s idx-signal-motherduck -w | wc -c
```

The second command counts the characters in the stored token without showing
it. A MotherDuck token is a long JWT, so expect a large number (several
hundred). A small number such as 12 means something else was on the clipboard:
redo steps 2 to 5 with a fresh token.

## 6. Using the token on your laptop

Commands that talk to MotherDuck read the token from the environment variable
`MOTHERDUCK_TOKEN`. Set it for one command only, taking the value from the
Keychain, for example:

```
MOTHERDUCK_TOKEN="$(security find-generic-password -s idx-signal-motherduck -w)" uv run idx cloud-bootstrap
```

The value is never printed and never stays in your shell. Do not `export` it.
Optionally set `MOTHERDUCK_DATABASE=<NAME>` to use a database name other than
the default `idx_signal`.

## Security note

The token is full access to your MotherDuck account (which holds nothing but
this project's data, and that can be rebuilt from the local files). If it may
have leaked, revoke it right away in MotherDuck: Settings, Access Tokens,
revoke `idx-signal-github`. Then create a new token and repeat steps 2 to 5 to
replace both copies (GitHub secret and Keychain).

## Checklist

Tick each line, then tell Claude "setup done".

- [ ] MotherDuck account exists on the free Lite plan, with no card added.
- [ ] `gh secret list` shows `MOTHERDUCK_TOKEN` (run it inside the repo folder).
- [ ] The Keychain item exists:
      `security find-generic-password -s idx-signal-motherduck >/dev/null && echo ok`
      prints `ok`.
- [ ] The clipboard is cleared (`pbcopy < /dev/null`).
- [ ] GitHub Actions email notifications are on (GitHub, Settings,
      Notifications, "Actions"), so a failed scheduled run reaches you.
