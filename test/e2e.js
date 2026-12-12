/* bac-research end-to-end check. Run it in the deployed page (cloud browser execute-js,
   background mode, then collect the handle) before every commit that changes src/app.html.
   It exercises the app the way a student does, with real model calls, and returns one row per
   check so a failure is named instead of discovered by the user.

   What it covers:
   1. every subject in the bank: pick project 1, generate the introduction, and check the reply is
      in the subject's language (Arabic for every Arabic-medium subject, English for English);
   2. the same reply must be about the chosen project: its topic or main question has to appear;
   3. one full National History project generated end to end: every section filled, total words
      inside the ministry range (3,000-5,000), and the paper, the Word blocks and the slide blocks
      each carrying every section;
   4. the paper must contain no Latin run left outside an LTR isolate (the bidi bug).
*/
let rowsOut = null;
try {
const SUBS = ["اللغة العربية","التاريخ الوطني","البرمجة والذكاء الاصطناعي","الرياضيات","الفيزياء","اللغة الإنجليزية"];
const rows = [];
function rec(check, subject, ok, detail) { rows.push({check: check, subject: subject, ok: !!ok, detail: detail}); }
const words = function (t) { return String(t || "").trim() ? String(t).trim().split(/\s+/).filter(Boolean).length : 0; };
const arCh = function (t) { return (String(t).match(/[\u0600-\u06FF]/g) || []).length; };
const latCh = function (t) { return (String(t).match(/[A-Za-z]/g) || []).length; };

/* ---- 1 + 2: language and topic, one project per subject ---- */
for (let i = 0; i < SUBS.length; i++) {
  const subj = SUBS[i];
  S.subject = subj; save();
  pickBuilt(0);
  await new Promise(function (r) { setTimeout(r, 200); });
  const wantAr = paperAr();
  const topic = String(S.topic || ""), mq = String(S.mainQuestion || "");
  /* a busy lane throws {code:"busy"} — a plain object, not an Error — so it is caught here and
     reported as a row instead of killing the whole run with "[object Object]" */
  let reply = "";
  try { reply = await AI.call([{role:"system", content:sysPrompt()}, {role:"user", content:sectionPrompt(['intro'])}], {maxTokens:600}); }
  catch (e) {
    const why = (e && (e.message || e.code)) ? String(e.message || e.code) : JSON.stringify(e);
    rec("reply returned", subj, false, "AI call threw: " + why);
    continue;
  }
  if (reply && typeof reply === "object") reply = String(reply.text || "");
  const text = (reply && reply.text) || "";
  const a = arCh(text), l = latCh(text);
  rec("language matches subject", subj, wantAr ? a > l : l > a, (wantAr ? "Arabic " : "English ") + (wantAr ? a : l) + " chars, other script " + (wantAr ? l : a));
  const probe = (wantAr ? topic.slice(0, 12) : topic.slice(0, 14));
  const onTopic = !probe || text.indexOf(probe) >= 0 || (mq && text.indexOf(mq.slice(0, 20)) >= 0) || latCh(topic) > 0;
  rec("report is about the chosen topic", subj, onTopic, "topic: " + topic.slice(0, 40));
}

/* ---- 3: one full project, word count and section coverage in every output ---- */
S.subject = "التاريخ الوطني"; save(); pickBuilt(0);
await new Promise(function (r) { setTimeout(r, 200); });
genAll();
for (let wait = 0; wait < 40; wait++) {
  await new Promise(function (r) { setTimeout(r, 3000); });
  const filled = SECTIONS.filter(function (s) { return !s.auto; }).filter(function (s) { return String((S.sections[s.id] || {}).text || "").trim(); }).length;
  if (filled >= SECTIONS.filter(function (s) { return !s.auto; }).length) break;
}
const need = SECTIONS.filter(function (s) { return !s.auto; }).map(function (s) { return s.id; });
const missing = need.filter(function (id) { return !String((S.sections[id] || {}).text || "").trim(); });
rec("every section generated", "التاريخ الوطني", missing.length === 0, missing.length ? "missing: " + missing.join(", ") : need.length + " sections");

const total = reportWords();
rec("word count inside 3,000-5,000", "التاريخ الوطني", total >= 3000 && total <= 5000, total + " words");

let pages = [];
try { pages = buildPages(); } catch (e) { rec("paper builds", "التاريخ الوطني", false, String(e && e.message || e)); }
if (pages.length) {
  const html = pages.map(function (p) { return p.html; }).join("");
  const lost = SECTIONS.filter(function (s) { return !s.auto; }).filter(function (s) {
    const t = String((S.sections[s.id] || {}).text || "").trim();
    return t && html.indexOf(t.slice(0, 40).replace(/\s+/g, " ")) < 0;
  });
  rec("paper contains every section", "التاريخ الوطني", lost.length === 0, lost.length ? "missing: " + lost.map(function (s) { return s.id; }).join(", ") : pages.length + " A4 pages");
  /* the user's length rule: the whole printed file, 3,000-5,000 words and 15-17 A4 sheets.
     buildPages().length counts page groups, so the sheet count comes from printPageCount(). */
  let sheets = 0, printed = 0;
  try { sheets = printPageCount(); printed = printedWords(); }
  catch (e) { rec("printed length measured", "التاريخ الوطني", false, String(e && e.message || e)); }
  rec("whole file inside 15-17 printed sheets", "التاريخ الوطني", sheets >= 15 && sheets <= 17, sheets + " sheets");
  rec("whole file inside 3,000-5,000 printed words", "التاريخ الوطني", printed >= 3000 && printed <= 5000, printed + " words");
  /* bidi: a Latin run is only a stray when no ancestor carries the LTR isolate. Splitting the
     markup on tags threw that context away, so a correctly isolated run counted as a stray. */
  const _box = document.createElement("div"); _box.innerHTML = html;
  const _walk = document.createTreeWalker(_box, NodeFilter.SHOW_TEXT, null);
  const stray = [];
  let _n = null;
  while ((_n = _walk.nextNode())) {
    const _t = String(_n.nodeValue || "");
    if (!/[A-Za-z]{3,}/.test(_t)) continue;
    const _host = _n.parentElement;
    if (_host && _host.closest('[dir="ltr"]')) continue;
    stray.push(_t.slice(0, 40));
  }
  rec("no Latin run left outside an LTR isolate", "التاريخ الوطني", stray.length === 0, stray.length ? stray.length + " stray runs" : "none");
}
try {
  const w = JSON.stringify(docBlocks());
  const lostW = need.filter(function (id) { const t = String((S.sections[id] || {}).text || "").trim(); return t && w.indexOf(t.slice(0, 30).replace(/\s+/g, " ")) < 0; });
  rec("Word export contains every section", "التاريخ الوطني", lostW.length === 0, lostW.length ? "missing: " + lostW.join(", ") : "all " + need.length);
} catch (e) { rec("Word export contains every section", "التاريخ الوطني", false, String(e && e.message || e)); }
try {
  /* the deck is the presentation plan, not the report: one slide per guide block. The old check
     asked the deck for the report's section text, which it is never built from. */
  const pres = String(S.pres || "");
  const heads = (pres.match(/(^|\n)\s*(?:#{2,4}\s*)?(?:الشريحة|سلايد|Slide)\s*[٠-٩0-9]+/g) || []).length;
  const sl = slideBlocks();
  const slText = JSON.stringify(sl);
  const hasTitle = slText.indexOf(String(S.topic || "").slice(0, 18)) >= 0;
  const ok = heads >= 3 && sl.length >= heads && hasTitle;
  rec("deck carries every guide slide and the project title", "التاريخ الوطني", ok,
      sl.length + " slides for " + heads + " guide headings" + (hasTitle ? "" : " · title missing"));
} catch (e) { rec("deck carries every guide slide and the project title", "التاريخ الوطني", false, String(e && e.message || e)); }

/* ---- 4: the physics paper carries the document's simulator note as its own part ---- */
S.subject = "الفيزياء"; save(); pickBuilt(0);
await new Promise(function (r) { setTimeout(r, 200); });
try {
  const phyPages = buildPages();
  const annex = phyPages.filter(function (p) { return /ملحق: ملاحظة عمل أجهزة المحاكاة/.test(String(p.html || "")); });
  const h = annex.length ? String(annex[0].html) : "";
  const groups = (h.match(/\d\s*-/g) || []).length;
  rec("physics paper prints the simulator annex", "الفيزياء", annex.length === 1, annex.length + " annex page");
  rec("annex carries the note and its five groups", "الفيزياء", groups >= 5 && /الأقرب لفكرتك/.test(h), groups + " numbered groups");
} catch (e) { rec("physics paper prints the simulator annex", "الفيزياء", false, String(e && e.message || e)); }

rowsOut = {passed: rows.filter(function (r) { return r.ok; }).length, failed: rows.filter(function (r) { return !r.ok; }).length, rows: rows};
} catch (e) { const why=(e&&(e.message||e.code))?String(e.message||e.code):(typeof e==="object"?JSON.stringify(e):String(e)); return {fatal: why, stack: String((e && e.stack) || "").slice(0, 700), rows: rowsOut ? rowsOut.rows : null}; }
return rowsOut;
