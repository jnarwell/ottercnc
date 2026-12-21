// Password gate for /stats. The password is the Pages secret STATS_PASSWORD
// (set with wrangler pages secret put). Any username works.
async function digest(s) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
}
async function sameSecret(a, b) {
  const [x, y] = await Promise.all([digest(a), digest(b)]);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

export async function onRequest({ request, env, next }) {
  const deny = () => new Response("Sign in to see OtterCNC stats.", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="OtterCNC stats", charset="UTF-8"', "Cache-Control": "no-store" },
  });
  if (!env.STATS_PASSWORD) return new Response("Stats are not configured.", { status: 503 });
  const auth = request.headers.get("authorization") || "";
  if (!auth.startsWith("Basic ")) return deny();
  let pass = "";
  try { pass = atob(auth.slice(6)).split(":").slice(1).join(":"); } catch { return deny(); }
  if (!(await sameSecret(pass, env.STATS_PASSWORD))) return deny();

  const res = await next();
  const out = new Response(res.body, res);
  out.headers.set("Cache-Control", "no-store");
  out.headers.set("X-Robots-Tag", "noindex, nofollow");
  return out;
}
