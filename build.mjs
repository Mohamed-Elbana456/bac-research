#!/usr/bin/env node
/* Build the deployed page.
   src/app.html is the readable app (HTML + CSS + JS) — the file you actually edit.
   SHELL below is the outer page that loads it: it gzips nothing itself, it unpacks the base64
   payload this script embeds and writes the app into the document.
   Usage: node build.mjs   ->  writes index.html, which is what GitHub Pages serves.
*/
import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync, gunzipSync } from 'node:zlib';

const SHELL = "<!DOCTYPE html>\n<html lang=\"ar\" dir=\"rtl\">\n<head>\n<meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>\u00d9\u0085\u00d9\u008f\u00d9\u0086\u00d8\u00ac\u00d9\u0090\u00d8\u00b2 \u00e2\u0080\u0094 \u00d9\u0085\u00d8\u00b3\u00d8\u00a7\u00d8\u00b9\u00d8\u00af \u00d8\u00a7\u00d9\u0084\u00d9\u0085\u00d8\u00b4\u00d8\u00b1\u00d9\u0088\u00d8\u00b9\u00d8\u00a7\u00d8\u00aa \u00d8\u00a7\u00d9\u0084\u00d8\u00a8\u00d8\u00ad\u00d8\u00ab\u00d9\u008a\u00d8\u00a9 | \u00d8\u00a7\u00d9\u0084\u00d8\u00a8\u00d9\u0083\u00d8\u00a7\u00d9\u0084\u00d9\u0088\u00d8\u00b1\u00d9\u008a\u00d8\u00a7 \u00d8\u00a7\u00d9\u0084\u00d9\u0085\u00d8\u00b5\u00d8\u00b1\u00d9\u008a\u00d8\u00a9</title>\n</head>\n<body style=\"margin:0;background:#f4f1ea\">\n<p style=\"font:16px system-ui;padding:28px;color:#16202e\">\u00d8\u00a8\u00d9\u008a\u00d8\u00aa\u00d9\u0085 \u00d8\u00aa\u00d8\u00ad\u00d9\u0085\u00d9\u008a\u00d9\u0084 \u00d8\u00a7\u00d9\u0084\u00d8\u00a3\u00d8\u00af\u00d8\u00a7\u00d8\u00a9\u00e2\u0080\u00a6</p>\n<script>\n__PAYLOAD__\n(function(){\n  var bin=atob(B), u=new Uint8Array(bin.length);\n  for(var i=0;i<bin.length;i++) u[i]=bin.charCodeAt(i);\n  var ds=new DecompressionStream(\"gzip\");\n  new Response(new Blob([u]).stream().pipeThrough(ds)).text().then(function(t){\n    document.open(); document.write(t); document.close();\n  });\n})();\n</script>\n</body>\n</html>\n";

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
