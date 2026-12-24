/* mattlock.ca/radio - Toronto Radio Ops, read-only.
   The Mac mini pushes a trimmed snapshot of the scanner (no home location, no controls, no audio) every 10 s (live) and 60 s (slow).
   People with the invitation link see it; nobody can control the radio from here.
   Secrets: PUSH_KEY (the Mac's), VIEW_KEY (the invitation). */
import { DurableObject } from "cloudflare:workers";

const BASE = "/radio";
const same = (a, b) => { if (typeof a !== "string" || typeof b !== "string" || !a || a.length !== b.length) return false; let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i); return d === 0; };
const cookieOf = (req, name) => { const m = (req.headers.get("cookie") || "").match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)")); return m ? decodeURIComponent(m[1]) : ""; };
const json = (o, status = 200) => new Response(typeof o === "string" ? o : JSON.stringify(o), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store, private", "x-robots-tag": "noindex" } });
const page = (title, body, status) => new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title><link rel="icon" href="https://mattlock.ca/radio/icon.png"><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#05080d;color:#e6f1f8;font:15px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Roboto,sans-serif}
.c{max-width:460px;margin:24px;padding:32px 34px;background:#0a1320;border:1px solid #13314a;border-radius:16px} h1{font-size:20px;margin:0 0 10px} p{margin:0 0 10px;color:#7f9bb0}</style></head><body><div class="c">${body}</div></body></html>`,
  { status, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "x-robots-tag": "noindex" } });
const CSP = "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com; img-src 'self' data: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://cdnjs.cloudflare.com; connect-src 'self'; font-src 'self' data: https://fonts.gstatic.com; frame-ancestors 'none'; base-uri 'self'; form-action 'none'";

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.hostname.startsWith("www.")) return Response.redirect(`https://${url.hostname.slice(4)}${url.pathname}${url.search}`, 301);
    if (!(url.pathname === BASE || url.pathname.startsWith(BASE + "/"))) return new Response("Not found", { status: 404 });
    const rest = url.pathname.slice(BASE.length) || "";
    const feed = env.FEED.get(env.FEED.idFromName("toronto"));
    const secure = url.protocol === "https:" ? "; Secure" : "";

    // the Mac pushes here
    if (rest === "/api/push" && req.method === "POST") {
      const bearer = (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
      if (!same(bearer, env.PUSH_KEY || "")) return json({ error: "no" }, 401);
      const part = url.searchParams.get("part");
      if (part !== "live" && part !== "slow" && part !== "app") return json({ error: "part" }, 400);
      let text = (req.headers.get("content-encoding") || "").includes("gzip") ? await new Response(req.body.pipeThrough(new DecompressionStream("gzip"))).text() : await req.text();
      if (text.length > 3000000) return json({ error: "too big" }, 413);
      try { JSON.parse(text); } catch (e) { return json({ error: "not json" }, 400); }
      await feed.put(part, text);
      return json({ ok: true });
    }
    // (19 Dec 2026) the live app runs on the Mac behind a Cloudflare Tunnel; this address just sends people there (one request per visit, nothing metered after that).
    // radio.mattlock.ca once its DNS record exists; until then the quick-tunnel address the Mac announces.
    if (rest === "" || rest === "/" || rest === "/app") {
      let target = "https://radio.mattlock.ca/";
      try { const a = JSON.parse(await feed.get("app") || "{}"); if (a.app_url && Date.now() / 1000 - (a.at || 0) < 7 * 86400) target = a.app_url.replace(/\/?$/, "/"); } catch (e) {}
      return Response.redirect(target, 302);                                   // (24 Dec 2026) one app only: the read-only snapshot page (?view=1) is retired
    }
    if (rest === "") return Response.redirect(url.origin + BASE + "/" + url.search, 302);
    if (rest.startsWith("/join/")) {
      const t = rest.slice(6).replace(/[^A-Za-z0-9_-]/g, "");
      if (!same(t, env.VIEW_KEY || "")) return page("Invitation not valid", `<h1>This invitation is no longer valid</h1><p>Ask Matt for a new link.</p>`, 403);
      return new Response(null, { status: 302, headers: { location: BASE + "/", "set-cookie": `rv=${t}; Path=${BASE}/; HttpOnly; SameSite=Lax; Max-Age=31536000${secure}`, "cache-control": "no-store" } });
    }
    if (rest === "/robots.txt") return new Response("User-agent: *\nDisallow: /\n", { headers: { "content-type": "text/plain" } });
    if (rest === "/icon.png" || rest === "/favicon.ico") {                      // the scanner's own app icon, same as everywhere else
      const r = await env.ASSETS.fetch(new Request(url.origin + (rest === "/icon.png" ? "/icon-192.png" : "/favicon.ico")));
      return new Response(r.body, { status: r.status, headers: { "content-type": rest === "/icon.png" ? "image/png" : "image/x-icon", "cache-control": "public, max-age=86400" } });
    }
    const ok = same(cookieOf(req, "rv"), env.VIEW_KEY || "");
    if (rest.startsWith("/api/")) {
      if (!ok) return json({ error: "sign-in" }, 401);
      const part = rest.slice(5);
      if (part !== "live" && part !== "slow") return json({ error: "not found" }, 404);
      return json(await feed.get(part) || '{"at":0,"data":{}}');
    }
    if (!ok) return page("Invitation needed", `<h1>Toronto Radio Ops opens by invitation</h1><p>Open the personal invitation link. It is needed once on each device.</p>`, 403);
    if (rest === "/") {
      const r = await env.ASSETS.fetch(new Request(url.origin + "/index.html"));
      return new Response(r.body, { status: r.status, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-cache", "content-security-policy": CSP, "x-robots-tag": "noindex", "referrer-policy": "same-origin", "x-content-type-options": "nosniff", "x-frame-options": "DENY" } });
    }
    return new Response("Not found", { status: 404 });
  }
};

/* One object holds the latest snapshot: in memory for speed, in SQLite so a restart keeps the last picture. */
export class Feed extends DurableObject {
  constructor(ctx, env) { super(ctx, env); this.sql = ctx.storage.sql; this.sql.exec("CREATE TABLE IF NOT EXISTS parts(k TEXT PRIMARY KEY, v TEXT, at INTEGER)"); this.mem = {}; }
  async put(k, v) { this.mem[k] = v; this.sql.exec("INSERT INTO parts(k,v,at) VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, at=excluded.at", k, v, Date.now()); return true; }
  async get(k) { if (this.mem[k]) return this.mem[k]; const r = this.sql.exec("SELECT v FROM parts WHERE k=?", k).toArray()[0]; if (r) this.mem[k] = r.v; return r ? r.v : null; }
}
