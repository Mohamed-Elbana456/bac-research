/* Two-account isolation matrix, run in a browser on the API's own origin.
 *
 * Account A is signed in and tries every route that takes an id, using B's ids.
 * A row is a defect when A gets B's data, or when a route answers 200 to something
 * that is not A's. The owner rows are separate: the owner must see everything, a
 * student must see nothing of the owner's panel.
 *
 * Run it from a page on the API origin (the admin page or the deploy page):
 *   tools cloud_browser execute-js --script "$(cat test/isolation_matrix.js)"
 * It creates three throwaway students and deletes them at the end.
 */
const B = "/p/bac-research-d8e4";
const ROWS = [];
const stamp = Math.random().toString(16).slice(2, 7);

async function req(path, opts) {
  opts = opts || {};
  const headers = Object.assign({"Content-Type": "application/json"}, opts.headers || {});
  if (opts.token) headers["Authorization"] = "Bearer " + opts.token;
  const r = await fetch(B + path, {method: opts.method || "GET", headers: headers,
                                   body: opts.body ? JSON.stringify(opts.body) : undefined});
  let j = null;
  try { j = await r.json() } catch (e) { j = null }
  return {status: r.status, body: j, text: j ? JSON.stringify(j) : ""};
}

function row(route, expected, got, ok, note) {
  ROWS.push({route: route, expected: expected, got: got, verdict: ok ? "ok" : "DEFECT", note: note || ""});
}

async function signup(email, password) {
  const r = await req("/api/signup", {method: "POST", body: {email: email, password: password}});
  /* the server lowercases the address, so compare against what it stored, not what we sent */
  const stored = ((r.body || {}).student || {}).email || email.toLowerCase();
  return {token: (r.body || {}).token, id: ((r.body || {}).student || {}).id, email: stored};
}

/* ------------------------------------------------------------------ setup */
const A = await signup("isoA" + stamp + "@example.com", "iso-pass-1234");
const Bb = await signup("isoB" + stamp + "@example.com", "iso-pass-1234");
const C = await signup("isoC" + stamp + "@example.com", "iso-pass-1234");
const aTok = A.token, bTok = Bb.token;

const pa = await req("/api/projects", {method: "POST", token: aTok, body: {name: "مشروع A", state: {topic: "موضوع أ"}}});
const pb = await req("/api/projects", {method: "POST", token: bTok, body: {name: "مشروع B", state: {topic: "موضوع ب"}}});
const pc = await req("/api/projects", {method: "POST", token: C.token, body: {name: "مشروع C", state: {topic: "موضوع ج"}}});
const pidA = ((pa.body || {}).project || {}).id;
const pidB = ((pb.body || {}).project || {}).id;
const pidC = ((pc.body || {}).project || {}).id;

/* ------------------------------------------------------------------ A against B */
let r = await req("/api/projects", {token: aTok});
row("GET /api/projects (A's list)", "A's projects only", r.status + " · " + (r.body.projects || []).length + " project(s)",
    r.status === 200 && (r.body.projects || []).every(p => p.id !== pidB), (r.body.projects || []).map(p => p.id).join(","));

r = await req("/api/projects/" + pidB, {token: aTok});
row("GET /api/projects/<B>", "404", r.status, r.status === 404, (r.text || "").slice(0, 60));

r = await req("/api/projects/" + pidB, {method: "PUT", token: aTok, body: {state: {topic: "hacked"}, version: 1}});
row("PUT /api/projects/<B>", "404", r.status, r.status === 404, (r.text || "").slice(0, 60));

r = await req("/api/projects/" + pidB + "/rename", {method: "POST", token: aTok, body: {name: "hacked"}});
row("POST /api/projects/<B>/rename", "404", r.status, r.status === 404, "");

r = await req("/api/projects/" + pidB + "/events", {method: "POST", token: aTok, body: {kind: "x"}});
row("POST /api/projects/<B>/events", "404", r.status, r.status === 404, "");

r = await req("/api/projects/" + pidB + "/exports", {method: "POST", token: aTok, body: {kind: "pdf"}});
row("POST /api/projects/<B>/exports", "404", r.status, r.status === 404, "");

r = await req("/api/projects/" + pidB, {method: "DELETE", token: aTok});
row("DELETE /api/projects/<B>", "404", r.status, r.status === 404, "");

r = await req("/api/projects/" + pidB, {token: bTok});
row("B can still open their own project", "200, unchanged topic", r.status + " · " + ((r.body || {}).project || {}).state.topic,
    r.status === 200 && ((r.body || {}).project || {}).state.topic === "موضوع ب", "");

r = await req("/api/projects/doesnotexist" + stamp, {token: aTok});
row("GET /api/projects/<never existed>", "404", r.status, r.status === 404, "");

/* a project whose owner was deleted */
const ownerOfC = await req("/api/admin/students/" + C.id + "/delete", {method: "POST",
  headers: {"Authorization": "Bearer " + localStorage.getItem("munjez.admin.token")}, body: {confirm_email: C.email}});
r = await req("/api/projects/" + pidC, {token: aTok});
row("GET a project whose owner was deleted", "404", r.status, r.status === 404, "delete of C: " + ownerOfC.status);

/* revoked tokens */
const tmp = await req("/api/login", {method: "POST", body: {email: A.email, password: "iso-pass-1234"}});
const tmpTok = (tmp.body || {}).token;
await req("/api/logout", {method: "POST", token: tmpTok});
r = await req("/api/me", {token: tmpTok});
row("a token revoked by logout", "401", r.status, r.status === 401, "");

/* ------------------------------------------------------------------ the owner panel */
const adminRoutes = [
  ["GET /api/admin/overview", "GET", "/api/admin/overview"],
  ["GET /api/admin/students/<B>", "GET", "/api/admin/students/" + Bb.id],
  ["GET /api/admin/projects/<B>", "GET", "/api/admin/projects/" + pidB],
  ["GET /api/admin/settings", "GET", "/api/admin/settings"],
  ["GET /api/admin/actions", "GET", "/api/admin/actions"],
  ["GET /api/admin/export", "GET", "/api/admin/export"],
  ["GET /api/admin/invites", "GET", "/api/admin/invites"],
  ["GET /api/admin/errors", "GET", "/api/admin/errors"],
  ["GET /api/admin/usage", "GET", "/api/admin/usage"],
  ["GET /api/admin/status", "GET", "/api/admin/status"],
  ["GET /api/admin/whoami", "GET", "/api/admin/whoami"],
];
for (const [label, method, path] of adminRoutes) {
  r = await req(path, {method: method, token: aTok});
  row(label + " with a student token", "403", r.status, r.status === 403, (r.text || "").slice(0, 50));
}
r = await req("/api/admin/settings", {method: "POST", token: aTok, body: {patch: {signups_mode: "closed"}}});
row("POST /api/admin/settings with a student token", "403", r.status, r.status === 403, "");
r = await req("/api/admin/students/" + Bb.id + "/delete", {method: "POST", token: aTok, body: {confirm_email: Bb.email}});
row("DELETE B through the owner route with a student token", "403", r.status, r.status === 403, "");
r = await req("/api/me", {token: bTok});
row("B still exists after that attempt", "200", r.status, r.status === 200, "");
r = await req("/api/admin/students/" + Bb.id + "/password", {method: "POST", token: aTok, body: {}});
row("reset B's password with a student token", "403", r.status, r.status === 403, "");
r = await req("/api/admin/students/" + Bb.id + "/cap", {method: "POST", token: aTok, body: {cap: 1}});
row("set B's cap with a student token", "403", r.status, r.status === 403, "");

/* the error feed needs the owner or the shared key */
r = await req("/api/errors/feed", {token: aTok});
row("GET /api/errors/feed with a student token", "401", r.status, r.status === 401, "");
r = await req("/api/capacity", {token: aTok});
row("GET /api/capacity with a student token", "403", r.status, r.status === 403, "");

/* a student's own session must not carry anyone else's identity */
r = await req("/api/me", {token: aTok});
row("GET /api/me", "A's own email only", ((r.body || {}).student || {}).email,
    ((r.body || {}).student || {}).email === A.email && r.text.indexOf(Bb.email) < 0, "");

/* no self-service password change route exists at all */
r = await req("/api/me/password", {method: "POST", token: aTok, body: {password: "x"}});
row("POST /api/me/password (does not exist)", "404", r.status, r.status === 404, "");

/* ------------------------------------------------------------------ cleanup */
const otok = localStorage.getItem("munjez.admin.token");
for (const acct of [A, Bb]) {
  await req("/api/admin/students/" + acct.id + "/delete", {method: "POST",
    headers: {"Authorization": "Bearer " + otok}, body: {confirm_email: acct.email}});
}
const defects = ROWS.filter(x => x.verdict === "DEFECT");
return {rows: ROWS.length, defects: defects.length, failed: defects, table: ROWS.map(x => x.verdict + " | " + x.route + " | " + x.expected + " | " + x.got)};
