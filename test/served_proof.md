# Three-run proof on the served bundle

The rule: the numbers only count if they come from the bytes a student actually downloads.
So this runs against whatever `https://mohamed-elbana456.github.io/bac-research/` serves at that
moment, and the first line of the report is the served hash.

Execute-js has a 30-second cap per call, and a generation takes four to six minutes, so the
harness is a state machine: each call does one small step and leaves its state on `window.__proof`.

## Step 0 - served bytes (one call)

```js
const r = await fetch("https://mohamed-elbana456.github.io/bac-research/?cb=" + Date.now(), {cache: "no-store"});
const buf = await r.arrayBuffer();
const dig = await crypto.subtle.digest("SHA-256", buf);
const hex = Array.from(new Uint8Array(dig)).map(b => b.toString(16).padStart(2, "0")).join("");
const rb = rebuildShortJob.toString(), ij = individualJob.toString();
return {bytes: buf.byteLength, sha256: hex,
        keepsShortSections: rb.indexOf('state: prevText.trim()') >= 0 || rb.indexOf('"short"') >= 0,
        keepsShortIndividuals: rb.indexOf('state:"short"') >= 0,
        wholeReply: ij.indexOf("wordCount(whole)") >= 0,
        capStrip: typeof showCapStrip === "function"};
```

Record the hash. If `keepsShortSections` is false the bundle is older than 2fd64e5 and the run is
not the proof.

## Step 1 - start a run (one call, ~8s)

```js
const n = (window.__proof && window.__proof.runs.length) || 0;
const email = "proof" + n + "-" + Date.now() + "@example.com";
const su = await API.signup(email, "iso-test-pass-1");
API.setToken(su.token);
const proj = await API.create("PROOF " + (n + 1));
SESSION.projectId = proj.project.id; SESSION.version = proj.project.version || 1;
LANG = "ar"; S.lang = "ar";
S.subject = "التاريخ الوطني";
S.topic = ["دور ثورة ١٩١٩ في تشكيل الوعي الوطني المصري",
           "أثر القراءة الحرة على مهارات الكتابة عند طلاب الثانوي",
           "أثر وسائل التواصل الاجتماعي على تحصيل طلاب الثانوي"][n % 3];
S.level = "std"; S.group = 5;
S.members = [0,1,2,3,4].map(i => Object.assign({}, DEFAULT_MEMBERS[i % DEFAULT_MEMBERS.length], {name: ""}));
S.started = true; S.step = 4;
syncSections(); syncIndividuals(); save(); refreshAll();
window.__proof = window.__proof || {runs: []};
window.__proof.runs.push({email, project: proj.project.id, started: new Date().toISOString(), result: null});
genAll();
return {run: window.__proof.runs.length, email, project: proj.project.id};
```

## Step 2 - poll (repeat one call every ~100s until `running` is false)

```js
return {running: !!(typeof AI !== "undefined" && AI.running),
        wait: (Q.jobs||[]).filter(j => j.state === "wait").length,
        indWords: (S.individual||[]).map(m => String((m||{}).text||"").trim().split(/\s+/).filter(Boolean).length),
        appendix: {state: (S.sections.appendix||{}).state, chars: String((S.sections.appendix||{}).text||"").length},
        empty: Object.keys(S.sections).filter(k => !String((S.sections[k]||{}).text||"").trim()),
        words: printedWords(), sheets: printPageCount(), short: S.shortOfFloor || null,
        strip: (document.getElementById("runShort")||{}).innerText || null};
```

## Step 3 - record the run (one call, when idle)

```js
const run = window.__proof.runs[window.__proof.runs.length - 1];
run.result = {
  indWords: (S.individual||[]).map(m => String((m||{}).text||"").trim().split(/\s+/).filter(Boolean).length),
  appendixChars: String((S.sections.appendix||{}).text||"").length,
  empty: Object.keys(S.sections).filter(k => !String((S.sections[k]||{}).text||"").trim()),
  words: printedWords(), sheets: printPageCount(), short: S.shortOfFloor || null
};
// the retry button, for real: empty one research, click, watch the queue and the call count
const keep = S.individual[2].text; S.individual[2].text = ""; S.individual[2].state = "empty";
let last = null; const t0 = window.toast; window.toast = function(m,d){ last = m; return t0.apply(this, arguments) };
const refused = exportGuard(); const sentence = last; window.toast = t0;
const jobsBefore = (Q.jobs||[]).length;
document.getElementById("btnGenAll").click();
await new Promise(r => setTimeout(r, 5000));
run.exportRefusal = {refused, sentence};
run.retryClick = {jobsBefore, jobsAfter: (Q.jobs||[]).length, queued: (Q.jobs||[]).map(j => j.label)};
S.individual[2].text = keep; S.individual[2].state = "ready";
return run;
```

The click is the only honest way to test the button: it has to queue the missing part and make a
model call. Record the queue labels before and after; the label must name the missing part.

## Step 4 - cleanup

Delete each account created (`/api/admin/students/<id>/delete` with `{"confirm_email": email}` from
the owner panel), report the panel counts before and after, report the site outcome, release the
lease. Keep iso-a-test as the only full-paper account (cap 1000); the watch accounts stay at 200.

## What the report says, in this order

1. The served hash and byte count, first line.
2. For each of the three runs: which individual researches landed with word counts, the appendix
   characters, whether any section was empty, printed words, sheets, whether the shortfall flag was
   set, and the strip sentence if there was one.
3. The export refusal sentence, verbatim, and whether it named the missing research.
4. The retry click: queue before and after, the labels queued, and the model call it produced.
5. Anything that did not go to plan, in plain words, before any interpretation of it.
