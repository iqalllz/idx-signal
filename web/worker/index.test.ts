import { exportJWK, generateKeyPair, SignJWT } from "jose";
import { afterEach, beforeAll, expect, test, vi } from "vitest";
import worker, { type Env } from "./index";

const TEAM = "https://example.cloudflareaccess.com";
const SITE = "https://site.example";
let signer: CryptoKey;
let stranger: CryptoKey;
let publicKeys: string;

beforeAll(async () => {
  const pair = await generateKeyPair("RS256");
  signer = pair.privateKey;
  stranger = (await generateKeyPair("RS256")).privateKey;
  publicKeys = JSON.stringify({
    keys: [{ ...(await exportJWK(pair.publicKey)), kid: "one", alg: "RS256" }],
  });
  // Cloudflare's address with the public keys.
  vi.stubGlobal("fetch", async () => new Response(publicKeys));
});

const files = vi.fn(async (request: Request) => {
  const path = new URL(request.url).pathname;
  const type = path === "/data/today.json" ? "application/json" : "text/html";
  return new Response("the file", { headers: { "Content-Type": type } });
});
afterEach(() => files.mockClear());

const env: Env = { ASSETS: { fetch: files }, TEAM_DOMAIN: TEAM, POLICY_AUD: "ours" };

type Note = { audience?: string; issuer?: string; expires?: string; key?: CryptoKey };

function note({ audience = "ours", issuer = TEAM, expires = "1h", key = signer }: Note = {}) {
  return new SignJWT({ email: "reader@example.com" })
    .setProtectedHeader({ alg: "RS256", kid: "one" })
    .setAudience(audience)
    .setIssuer(issuer)
    .setExpirationTime(expires)
    .sign(key);
}

function ask(path: string, jwt?: string, settings = env) {
  const headers: HeadersInit = jwt ? { "Cf-Access-Jwt-Assertion": jwt } : {};
  return worker.fetch(new Request(SITE + path, { headers }), settings);
}

test("a visitor who logged in gets the file, and only their browser may keep it", async () => {
  const answer = await ask("/data/today.json", await note());
  expect(answer.status).toBe(200);
  expect(await answer.text()).toBe("the file");
  expect(answer.headers.get("Cache-Control")).toBe("private, no-cache");
  expect(answer.headers.get("X-Robots-Tag")).toBe("noindex");
});

test.each([{ TEAM_DOMAIN: undefined }, { POLICY_AUD: undefined }, { POLICY_AUD: " " }])(
  "without its settings the site is closed, even with a good note: %o",
  async (missing) => {
    const answer = await ask("/data/today.json", await note(), { ...env, ...missing });
    expect(answer.status).toBe(503);
    expect(files).not.toHaveBeenCalled();
  },
);

test("nobody gets in without a note", async () => {
  for (const path of ["/", "/data/today.json", "/assets/index.js"]) {
    expect((await ask(path)).status).toBe(403);
  }
  expect(files).not.toHaveBeenCalled();
});

test.each<[string, Note]>([
  ["another site", { audience: "theirs" }],
  ["another team", { issuer: "https://other.cloudflareaccess.com" }],
  ["an hour ago", { expires: "-1h" }],
])("a note for %s is refused", async (_name, wrong) => {
  expect((await ask("/", await note(wrong))).status).toBe(403);
  expect(files).not.toHaveBeenCalled();
});

test("a note signed by somebody else, or not signed at all, is refused", async () => {
  const text = (value: object) => btoa(JSON.stringify(value)).replaceAll("=", "");
  const claims = { aud: "ours", iss: TEAM, exp: Math.floor(Date.now() / 1000) + 3600 };
  const unsigned = `${text({ alg: "none" })}.${text(claims)}.`;
  for (const fake of [await note({ key: stranger }), unsigned, "nonsense"]) {
    expect((await ask("/", fake)).status).toBe(403);
  }
  expect(files).not.toHaveBeenCalled();
});

test("a pasted team address may end in a slash", async () => {
  const settings = { ...env, TEAM_DOMAIN: `${TEAM}/ ` };
  expect((await ask("/", await note(), settings)).status).toBe(200);
});

test("a page address gives the page, a missing data file does not", async () => {
  const jwt = await note();
  expect((await ask("/stock?ticker=BBCA", jwt)).status).toBe(200);
  expect((await ask("/data/stock/NONE.json", jwt)).status).toBe(404);
});

test("files with a fixed name are kept for a year", async () => {
  const answer = await ask("/assets/index-abc.js", await note());
  expect(answer.headers.get("Cache-Control")).toBe("private, max-age=31536000, immutable");
});
