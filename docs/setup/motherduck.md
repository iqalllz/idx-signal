# MotherDuck setup guide

You do these steps yourself, once. They create a free MotherDuck account (the
cloud home of the production data) and put its access token in two places: a
GitHub secret for the daily workflow, and your laptop's Keychain for one-off
commands. Nothing here needs a code change. When you finish, tick the checklist
at the bottom and tell Claude "setup done"; Claude then runs the first cloud
load.

**Rules for the whole guide**

- Run every command in your own terminal. Never type or paste the token
  itself anywhere: not on a command line, and not into a chat, an issue, a
  file, a commit or a screenshot. The steps below move it with the clipboard
  so you never see or type it.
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
   card MotherDuck cannot bill you: if you ever pass a free limit, it should
   slow (throttle) your queries instead of charging. Limits can change, so
   check https://motherduck.com/product/pricing/ for the current Lite limits.

## 2. Prepare the commands first, then copy the token

**Copying anything, including a command from this guide, replaces the token on
the clipboard. Copy the token last, and do not copy anything after it.**

1. Open a terminal **inside the `idx-signal` folder** (or add
   `--repo <OWNER>/idx-signal` to the gh command).
2. Type the line below (or paste it from this guide now, before you have the
   token), but **do not press Enter yet**:

   ```
   pbpaste | gh secret set MOTHERDUCK_TOKEN
   ```

   Nothing goes after `MOTHERDUCK_TOKEN` on this line, and you never type the
   token itself. `gh` reads the value from the pipe, so nothing is echoed.
3. In MotherDuck: Settings, Access Tokens, **Create token**. Choose type
   **Read/Write**, name it `idx-signal-github`, and click the copy button once.
   The token is shown only now.

## 3. Store it as a GitHub secret

Go back to the terminal and press Enter on the line you prepared. It prints a
line like "Set Actions secret MOTHERDUCK_TOKEN". The token is still on the
clipboard.

## 4. Store it in your laptop Keychain

**Type this command by hand. Do not copy it** from the guide, because that
would replace the token on the clipboard:

```
security add-generic-password -U -a "$USER" -s idx-signal-motherduck -w "$(pbpaste)"
```

`-U` updates the item if it already exists, so you can re-run this after
replacing the token. `$(pbpaste)` briefly puts the token in this command's
arguments, which is acceptable on a laptop only you use.

## 5. Check without showing the token, then clear the clipboard

```
security find-generic-password -s idx-signal-motherduck -w | cut -c1-3
security find-generic-password -s idx-signal-motherduck -w | grep -c ' '
security find-generic-password -s idx-signal-motherduck -w | wc -c
pbcopy < /dev/null
```

Expected: the first prints `eyJ` (every JWT starts that way), the second
prints `0` (no spaces, so it is not a pasted command), the third prints a few
hundred. If any check fails, the clipboard held something else when you ran
steps 3 and 4, so **the GitHub secret is wrong too**: redo steps 2 to 4 with a
fresh token (both the gh and the Keychain steps).

`gh secret list` shows only the secret's name, not whether its value is right.
The real test of the GitHub copy is a manual "Run workflow" on the Actions tab;
the real test of the laptop copy is `idx cloud-bootstrap` (step 6).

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
