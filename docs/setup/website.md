# Website setup guide

You do these steps yourself, once. They put the React site online at Cloudflare, behind
a login. Only the email addresses you allow can open it. The evening job updates it.

**The site is closed until the last step.** The program that hands out the files
(`web/worker/index.ts`) refuses everyone until the login is set up. And no numbers are
uploaded until you switch that on in step 7. A mistake on the way shows an error page,
not your signals.

The menu names below come from Cloudflare's documentation (read 2026-12-23). Cloudflare
moves its menus around, so a name can differ a little.

**Rules for the whole guide**

- A token is a password. Never paste one into a chat, an issue, a file, a commit or a
  screenshot. Each one below has exactly one place it goes.
- Commands go in the **Terminal app**, in a window opened inside the `idx-signal` folder.
- The code must be on `main` first: GitHub shows the "Publish site" button only then.

## Words used here

- **Worker**: a small program on Cloudflare's computers. Ours checks the login and hands
  out the site's files.
- **Zero Trust** and **Access**: Cloudflare's names for its login service.
- **Policy**: the list of who may log in.
- **AUD tag**: a long code that names our login, so a pass for another site is refused.

## 1. Make the Cloudflare account

1. Sign up at https://dash.cloudflare.com/sign-up and turn on two-factor login.
2. Open **Workers & Pages** once. Your sites get an address that ends in
   `<something>.workers.dev`. You can change `<something>` there, next to **Your
   subdomain**. Do it now, because later it changes the site's address.
3. Open **Zero Trust**. Choose a team name and the **Free** plan (up to 50 people).
   Cloudflare asks for payment details, also for the free plan, and says it does not
   charge for it. If you do not want to give them, stop here: the login needs this.

## 2. Let people log in with a code by email

A new account only knows Cloudflare's own login, so everyone would need a Cloudflare
account. Add the other way:

1. **Zero Trust**, then **Integrations**, then **Identity providers**.
2. **Add new identity provider**, then **One-time PIN**.

## 3. Give GitHub permission to upload

1. In Cloudflare, open https://dash.cloudflare.com/?to=/:account/api-tokens and click
   **Create Token**. Under **Permission policies**, open **Custom** and choose **Edit
   Cloudflare Workers**. Limit it to your one account.
2. Run this. It asks for the token; paste it there and press Enter. Nothing shows while
   you paste.

   ```bash
   gh secret set CLOUDFLARE_API_TOKEN
   ```

3. On **Workers & Pages**, copy the **Account ID**. Run this and paste it:

   ```bash
   gh secret set CLOUDFLARE_ACCOUNT_ID
   ```

## 4. Upload the site without numbers

```bash
gh workflow run publish-site.yml
```

After about two minutes there is a Worker called `idx-signal` under **Workers & Pages**.
Open its address. You should see:

> This site is closed: its login is not set up.

That is right: the lock works before the login exists.

## 5. Switch the login on

1. Open the Worker `idx-signal`, then its **Access** tab, then **Protect this Worker
   behind Access**. Choose **All traffic**. As the policy, choose **Cloudflare account**
   for now (only you). Click **Apply Access**.
2. Open **Zero Trust**, then **Access controls**, then **Applications**, and edit the new
   application:
   - Add a policy with the action **Allow** and the rule **Emails**. Enter your address
     and the addresses of the people you invite. Never use **Everyone**.
   - Check that **One-time PIN** is one of its login methods.
   - Under **Additional settings**, copy the **Application Audience (AUD) Tag**.
3. Your team name is under **Zero Trust**, then **Settings**.
4. Go back to the Worker: **Settings**, then **Variables and Secrets**. Add two, both of
   the type **Secret**, and click **Deploy**:

   | Name | Value |
   |---|---|
   | `TEAM_DOMAIN` | `https://<your team name>.cloudflareaccess.com` |
   | `POLICY_AUD` | the AUD tag |

   Later uploads keep them.

## 6. Test the login

Use a private window each time, so that an old login does not help you.

| Try this | You should see |
|---|---|
| Open the site | Cloudflare's login page |
| Log in with your address | The site, with "The data did not load" on each page |
| Ask for a code with an address you did not allow | No code arrives |
| Open `<address>/data/today.json` in a new private window | The login page, not a file |

Do not go on until all four are right.

## 7. Switch the numbers on

```bash
gh variable set PUBLISH_DATA --body true
```

```bash
gh workflow run publish-site.yml
```

After about five minutes the site shows your signals. From now on the evening job
updates it, a few minutes after the digest.

## 8. Point the digest at the new site

Only when you are happy with it. The links in new digests then open this site; it has
the same addresses as the Streamlit app, so nothing else changes.

```bash
gh variable set DASHBOARD_URL --body "https://idx-signal.<something>.workers.dev"
```

To go back, set the Streamlit address again.

## Later

- **Invite or remove somebody**: change the emails in the policy from step 5. A person
  who is logged in stays so until the session ends; to stop it at once, revoke their
  session in Zero Trust.
- **Stop updating**: `gh variable set PUBLISH_DATA --body false`. The numbers that are
  online stay there. A run by hand then uploads the site without numbers, which takes
  them off the site.
- **Remove everything**: delete the Worker in Cloudflare, then the token.

## Troubleshooting

| You see | Do this |
|---|---|
| "This site is closed: its login is not set up." | `TEAM_DOMAIN` or `POLICY_AUD` is missing. Check the names, letter by letter. |
| "This site is private. Log in to see it." after logging in | One of the two values is wrong, or **Access** is off. Copy the AUD tag again. |
| "The data did not load" after step 7 | The login ended: reload the page. If that does not help, look at the last "Publish site" run. |
| The run stops at "Upload to Cloudflare" | Code 10000 means the token or the account ID is wrong. Repeat step 3. The full message is hidden because the log is public. |
| Telegram says "website update" failed | The digest is fine and the site still shows the day before. Start "Publish site" again. |
