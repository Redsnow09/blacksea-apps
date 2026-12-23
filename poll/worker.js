/* «Свет есть / нет»: people of one queue answer whether they have power now; the app shows the share by town.
   POST /v {d,r,g,k,town,v}  d — the phone's own random number (32 hex), r — region, g — queue, k — the schedule interval,
                              town — "Name|District" or "", v — "yes" | "no" | "" (take the answer back). One answer per phone and queue.
   GET  /t?r=&g=&k=          {q:{yes,no}, c:[{n,yes,no}]} for that queue and interval over the last two hours.
   Stored: a hash of d, region, queue, interval, town, answer, time. No address, name, account or IP. Rows go after a day.
   Each region is its own Durable Object with its own small SQLite table. */
import { DurableObject } from 'cloudflare:workers';
const REG = new Set(['kyiv','kyiv-region','dnipro','odesa','poltava','volyn','zhytomyr','zakarpattia','zaporizhzhia','ivano-frankivsk','kirovohrad','lviv','mykolaiv','rivne','sumy','kharkiv','khmelnytskyi','cherkasy','chernivtsi','chernihiv']);
const WIN = 2 * 3600e3, KEEP = 26 * 3600e3, CHANGE = 60e3;
const J = (o, s = 200, age = 0) => new Response(JSON.stringify(o), { status: s, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': age ? 'public, max-age=' + age : 'no-store' } });
const ok = (x, n) => typeof x === 'string' && x.length <= n && !/[\u0000-\u001f]/.test(x);
async function hash(d) { const b = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('lampochka:' + d)); return [...new Uint8Array(b)].slice(0, 16).map(x => x.toString(16).padStart(2, '0')).join('') }

export class Poll extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env); this.sql = ctx.storage.sql;
    this.sql.exec('CREATE TABLE IF NOT EXISTS votes (h TEXT NOT NULL, g TEXT NOT NULL, k TEXT NOT NULL, town TEXT NOT NULL DEFAULT \'\', v INTEGER NOT NULL, t INTEGER NOT NULL, PRIMARY KEY (h, g))');
    this.sql.exec('CREATE INDEX IF NOT EXISTS votes_q ON votes (g, k, t)');
  }
  tally(g, k) {
    const q = { yes: 0, no: 0 }, c = [];
    for (const x of this.sql.exec('SELECT town, SUM(v=1) y, SUM(v=0) n FROM votes WHERE g=? AND k=? AND t>? GROUP BY town', g, k, Date.now() - WIN)) {
      q.yes += x.y; q.no += x.n; if (x.town) c.push({ n: x.town, yes: x.y, no: x.n });
    }
    return { q, c };
  }
  vote(h, g, k, town, v) {
    const now = Date.now();
    if (v === '') this.sql.exec('DELETE FROM votes WHERE h=? AND g=?', h, g);
    else {
      const val = v === 'yes' ? 1 : 0, old = [...this.sql.exec('SELECT k, v, t FROM votes WHERE h=? AND g=?', h, g)][0];
      if (old && old.k === k && old.v !== val && now - old.t < CHANGE) return null;
      this.sql.exec('INSERT INTO votes (h,g,k,town,v,t) VALUES (?,?,?,?,?,?) ON CONFLICT(h,g) DO UPDATE SET k=excluded.k, town=excluded.town, v=excluded.v, t=excluded.t', h, g, k, town, val, now);
    }
    this.ctx.storage.getAlarm().then(a => { if (a == null) this.ctx.storage.setAlarm(now + 3600e3) });
    return this.tally(g, k);
  }
  async alarm() {
    this.sql.exec('DELETE FROM votes WHERE t<?', Date.now() - KEEP);
    if ([...this.sql.exec('SELECT 1 FROM votes LIMIT 1')].length) await this.ctx.storage.setAlarm(Date.now() + 3600e3);
  }
}

/* Second address of the schedule files, for phones that cannot reach GitHub: GET /r/own/<region>.json or /r/oud/<region>.json.
   Fresh from GitHub when it answers (cached for a minute); otherwise the last good copy, kept in the Durable Object Files. */
const SRC = { own: 'https://raw.githubusercontent.com/Redsnow09/blacksea-apps/data/regions/', oud: 'https://raw.githubusercontent.com/uapowerguardkit/outage-data-ua/main/data/' };
export class Files extends DurableObject {
  constructor(ctx, env) { super(ctx, env); this.sql = ctx.storage.sql; this.sql.exec('CREATE TABLE IF NOT EXISTS f (k TEXT PRIMARY KEY, body TEXT NOT NULL, t INTEGER NOT NULL)') }
  put(k, body) { this.sql.exec('INSERT INTO f (k, body, t) VALUES (?, ?, ?) ON CONFLICT(k) DO UPDATE SET body=excluded.body, t=excluded.t', k, body, Date.now()) }
  get(k) { const r = [...this.sql.exec('SELECT body, t FROM f WHERE k=?', k)][0]; return r ? { body: r.body, t: r.t } : null }
}
async function mirror(u, env, ctx) {
  const m = u.pathname.match(/^\/r\/(own|oud)\/([a-z_-]{2,24})\.json$/);
  if (!m) return J({ error: 'not found' }, 404);
  const k = m[1] + '/' + m[2], store = env.FILES.get(env.FILES.idFromName('files'));
  try {
    const r = await fetch(SRC[m[1]] + m[2] + '.json', { cf: { cacheTtl: 60, cacheEverything: true }, headers: { 'user-agent': 'lampochka-mirror' } });
    if (r.ok) {
      const body = await r.text();
      if (body.startsWith('{')) { ctx.waitUntil(store.put(k, body)); return new Response(body, { headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'public, max-age=60', 'x-from': 'github' } }) }
    }
  } catch (e) { /* GitHub did not answer: the last copy below */ }
  const last = await store.get(k);
  if (!last) return J({ error: 'unavailable' }, 502);
  return new Response(last.body, { headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-from': 'copy', 'x-copy-age': String(Math.round((Date.now() - last.t) / 1000)) } });
}

const ckey = (u, r, g, k) => new Request(u.origin + '/t?r=' + encodeURIComponent(r) + '&g=' + encodeURIComponent(g) + '&k=' + encodeURIComponent(k));
export default {
  async fetch(req, env, ctx) {
    const u = new URL(req.url);
    if (req.method === 'GET' && u.pathname.startsWith('/r/')) return mirror(u, env, ctx);
    if (req.method === 'GET' && u.pathname === '/t') {
      const r = u.searchParams.get('r') || '', g = u.searchParams.get('g') || '', k = u.searchParams.get('k') || '';
      if (!REG.has(r) || !g || !ok(g, 60) || !k || !ok(k, 80)) return J({ error: 'bad' }, 400);
      const key = ckey(u, r, g, k), hit = await caches.default.match(key); if (hit) return hit;
      const res = J(await env.POLL.get(env.POLL.idFromName(r)).tally(g, k), 200, 20); ctx.waitUntil(caches.default.put(key, res.clone())); return res;
    }
    if (req.method === 'POST' && u.pathname === '/v') {
      let b; try { b = await req.json() } catch { return J({ error: 'bad' }, 400) }
      const { d, r, g, k, town = '', v } = b || {};
      if (!/^[0-9a-f]{32}$/.test(d || '') || !REG.has(r) || !g || !ok(g, 60) || !k || !ok(k, 80) || !ok(town, 90) || !['yes', 'no', ''].includes(v)) return J({ error: 'bad' }, 400);
      const res = await env.POLL.get(env.POLL.idFromName(r)).vote(await hash(d), g, k, town, v);
      if (!res) return J({ error: 'soon' }, 429);
      ctx.waitUntil(caches.default.delete(ckey(u, r, g, k)));
      return J(res);
    }
    return J({ error: 'not found' }, 404);
  }
};
