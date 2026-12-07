# MotherDuck setup guide

You do these steps yourself, once. They create a free MotherDuck account (the
cloud home of the production data) and put its access token in two places: a
GitHub secret for the daily workflow, and your laptop's Keychain for one-off
commands. Nothing here needs a code change. When you finish, tick the checklist
at the bottom; the next step is the first cloud load, `idx cloud-bootstrap`
(step 5).

**Rules for the whole guide**

- Run every command in your own terminal (zsh, the macOS default). Never put
  the token on a command line, and never paste it into a chat, an issue, a
  file, a commit or a screenshot. The one place you paste it is the hidden
  prompt in step 2, which shows nothing on screen.
- Words in `<ANGLE_BRACKETS>` are placeholders: replace them with your own
  value (without the brackets).

## Words used here

- **MotherDuck**: DuckDB (the database you already use on your laptop) running
  as a cloud service. Same SQL, same dbt project; the data lives on their
  servers instead of in a file.
- **Lite plan**: MotherDuck's free plan. It needs no payment card.
- **Access token**: a long secret string (a JWT, about 500 characters)
  that proves "I am this MotherDuck account". Anyone holding it has full access
  to the account, so it is handled with care.
- **GitHub secret**: an encrypted value stored in your repository settings.
  The workflow can read it; nobody can read it back, not even you.
- **Keychain**: the macOS password store. The `security` command reads and
  writes it from the terminal.
- **Clipboard**: what you last copied. Copying anything, even a command from
  this guide, replaces what was there. `pbcopy < /dev/null` empties it.

## 1. Create the account (free, no card)

1. Go to https://motherduck.com and sign up.
2. Stay on the free **Lite** plan. **Do not add a payment card.** Without a
   card MotherDuck cannot bill you: if you ever pass a free limit, it should
   slow (throttle) your queries instead of charging. Limits can change, so
   check https://motherduck.com/product/pricing/ for the current Lite limits.

## 2. Create the token and store it in your Keychain

1. In MotherDuck: Settings, Access Tokens, **Create token**. Choose type
   **Read/Write** and name it `idx-signal-github`. The token is shown only
   once, so **leave this dialog open** and do not copy it yet.
2. Open a terminal **inside the `idx-signal` folder** (step 3 needs the repo).
   Copy this command from the guide and run it:

   ```
   read -rs "T?Paste MotherDuck token: " && printf 'add-generic-password -U -a %s -s idx-signal-motherduck -w %s\n' "$USER" "$T" | security -i >/dev/null && unset T && pbcopy < /dev/null && echo && echo saved
   ```

3. **Only after the prompt `Paste MotherDuck token:` appears**, click the
   token's copy button in MotherDuck, press Cmd+V in the terminal, then Enter.
   Nothing shows while you paste; that is intended. It prints `saved`, and the
   clipboard is emptied for you.

Why it works this way:

- `security add-generic-password ... -w` with no value asks for the password at
  a hidden prompt, but that prompt keeps only the **first 128 characters**.
  MotherDuck tokens are about 500, so a token stored that way is silently cut
  off and fails later. Never use `-w` without a value here.
- Here the token goes from `read -rs` (a hidden prompt of your shell, no limit)
  into a shell variable, then to `security -i`, which reads its commands from
  standard input. So the token is never on a command line where other programs
  could list it.
- Copying a command from this guide **overwrites the clipboard**. That is why
  you copy the command first and the token last, and why you should never
  fetch the token with `pbpaste` after copying anything else.

`-U` updates the item if it exists, so you can rerun this when you replace the
token.

## 3. Set the GitHub secret from the Keychain

Still inside the `idx-signal` folder:

```
security find-generic-password -s idx-signal-motherduck -w | gh secret set MOTHERDUCK_TOKEN
```

It prints a line like "Set Actions secret MOTHERDUCK_TOKEN". The clipboard is
not involved, so nothing you copy in between can corrupt it.

## 4. Check without showing the token

```
security find-generic-password -s idx-signal-motherduck -w | awk -F. '{print length($0), NF}'
```

Expected: about `500` and `3`: the length, and the number of dot-separated
parts (a JWT has three). A length near 128 means the token was cut off; `3`
missing means something other than a token was stored. Either way, create a
new token and repeat steps 2 and 3.

`gh secret list` shows only the secret's name, not whether its value is right,
but step 3 copies the very Keychain value you check here, so a good check
means the GitHub copy is good too.
The real test of the GitHub copy is a manual run of the workflow, which works
only after `daily.yml` is on the default branch (`main`): the "Run workflow"
button on the Actions tab and `gh workflow run daily.yml` do not exist before
that (you get a 404), and the weekday schedule also fires only from `main`.
The real test of the laptop copy is `idx cloud-bootstrap` (step 5).

## 5. Using the token on your laptop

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
this project's data). Note that this data is not only a copy: raw rows loaded
by the daily workflow exist only in MotherDuck (see "Where the raw data lives"
in `docs/study/phase-3.md`), so keep the account safe. If it may
have leaked, revoke it right away in MotherDuck: Settings, Access Tokens,
revoke `idx-signal-github`. Then create a new token and repeat steps 2 to 4 to
replace both copies (GitHub secret and Keychain).

## Checklist

Tick each line.

- [ ] MotherDuck account exists on the free Lite plan, with no card added.
- [ ] `gh secret list` shows `MOTHERDUCK_TOKEN` (run it inside the repo folder).
- [ ] The Keychain item exists:
      `security find-generic-password -s idx-signal-motherduck >/dev/null && echo ok`
      prints `ok`.
- [ ] The check in step 4 printed about `500 3`.
- [ ] GitHub Actions email notifications are on (GitHub, Settings,
      Notifications, "Actions"), so a failed scheduled run reaches you.
