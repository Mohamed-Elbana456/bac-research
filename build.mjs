#!/usr/bin/env node
/* Build the deployed page.
   src/app.html is the readable app (HTML + CSS + JS) — the file you actually edit.
   SHELL below is the outer page that loads it: it gzips nothing itself, it unpacks the base64
   payload this script embeds and writes the app into the document.
   Usage: node build.mjs   ->  writes index.html, which is what GitHub Pages serves.
*/
import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync, gunzipSync } from 'node:zlib';

const SHELL = `<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>مُنجِز — مساعد المشروعات البحثية | البكالوريا المصرية</title>
</head>
<body style="margin:0;background:#f4f1ea">
<p style="font:16px system-ui;padding:28px;color:#16202e">يتم تحميل الأداة…</p>
<script>
__PAYLOAD__
(function(){
  var bin=atob(B), u=new Uint8Array(bin.length);
  for(var i=0;i<bin.length;i++) u[i]=bin.charCodeAt(i);
  var ds=new DecompressionStream("gzip");
  new Response(new Blob([u]).stream().pipeThrough(ds)).text().then(function(t){
    document.open(); document.write(t); document.close();
  });
})();
</script>
</body>
</html>`;
const app = readFileSync('src/app.html', 'utf8');
const b64 = gzipSync(Buffer.from(app, 'utf8'), { level: 9 }).toString('base64');
const chunks = [];
for (let i = 0; i < b64.length; i += 100) chunks.push(b64.slice(i, i + 100));
const payload = 'var B="";\n' + chunks.map(c => 'B+="' + c + '";').join('\n');

if (!SHELL.includes('__PAYLOAD__')) throw new Error('shell has no __PAYLOAD__ marker');
const out = SHELL.replace('__PAYLOAD__', payload);
writeFileSync('index.html', out);

/* prove the payload round-trips before anyone deploys it */
const back = out.match(/B\+="([^"]*)";/g).map(s => s.slice(4, -2)).join('');
const decoded = gunzipSync(Buffer.from(back, 'base64')).toString('utf8');
if (decoded !== app) throw new Error('round-trip mismatch: index.html would not serve src/app.html');
console.log('index.html written: ' + out.length + ' bytes from src/app.html (' + app.length + ' chars)');
