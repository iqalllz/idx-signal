// The lock on the website. Cloudflare runs this small program for every request,
// before it hands out any file.
//
// Cloudflare Access shows the login page and adds a signed note (a JWT) to each request
// of a visitor who logged in. The note is checked here again. So if Access is ever
// switched off, or was never switched on, the site refuses everyone: it is closed
// unless a login is proven, not open until somebody remembers to close it.
import { createRemoteJWKSet, type JWTVerifyGetKey, jwtVerify } from "jose";

export type Env = {
  /** The built site. `fetch` returns the file for a request. */
  ASSETS: { fetch(request: Request): Promise<Response> };
  /** Such as https://<team>.cloudflareaccess.com: who signs the notes. */
  TEAM_DOMAIN?: string;
  /** The "AUD tag" of our own login: a note for another site of the team is no good. */
  POLICY_AUD?: string;
};

const HEADERS = {
  // The browser may only load things from this site, and no other site may frame it.
  "Content-Security-Policy":
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;" +
    " object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
  "Referrer-Policy": "same-origin",
  "X-Content-Type-Options": "nosniff",
  "X-Robots-Tag": "noindex",
};

function refuse(status: number, words: string): Response {
  const headers = { ...HEADERS, "Content-Type": "text/plain", "Cache-Control": "no-store" };
  return new Response(words, { status, headers });
}

// Cloudflare's public keys, kept between requests. jose fetches them again when a note
// is signed with a key it does not know (Cloudflare changes its keys every few weeks).
const keysOf = new Map<string, JWTVerifyGetKey>();

function keys(team: string): JWTVerifyGetKey {
  let found = keysOf.get(team);
  if (!found) {
    found = createRemoteJWKSet(new URL(`${team}/cdn-cgi/access/certs`));
    keysOf.set(team, found);
  }
  return found;
}

async function loggedIn(request: Request, team: string, audience: string): Promise<boolean> {
  const note = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!note) return false;
  try {
    // Checks the signature, who signed it, for which site, and that it has not expired.
    await jwtVerify(note, keys(team), { issuer: team, audience, algorithms: ["RS256"] });
    return true;
  } catch {
    return false;
  }
}

function cacheRule(path: string): string {
  // Names in /assets/ change with their contents, so a copy never goes stale. The rest
  // changes every evening. "private": only the visitor's own browser may keep a copy.
  return path.startsWith("/assets/")
    ? "private, max-age=31536000, immutable"
    : "private, no-cache";
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    // A pasted setting can end in a space or a slash.
    const team = env.TEAM_DOMAIN?.trim().replace(/\/+$/, "");
    const audience = env.POLICY_AUD?.trim();
    if (!team || !audience) return refuse(503, "This site is closed: its login is not set up.");
    if (!(await loggedIn(request, team, audience))) {
      return refuse(403, "This site is private. Log in to see it.");
    }

    const { pathname } = new URL(request.url);
    const file = await env.ASSETS.fetch(request);
    // An unknown address gets index.html, because React decides what to show there. A
    // missing data file must not: the page would try to read HTML as numbers.
    const isPage = file.headers.get("Content-Type")?.startsWith("text/html");
    if (pathname.startsWith("/data/") && isPage) return refuse(404, "No such file.");

    const answer = new Response(file.body, file);
    for (const [name, value] of Object.entries(HEADERS)) answer.headers.set(name, value);
    answer.headers.set("Cache-Control", cacheRule(pathname));
    return answer;
  },
};
