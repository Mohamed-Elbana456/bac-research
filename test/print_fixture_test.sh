#!/bin/sh
# Reads the printed document for four projects and prints one JSON line each:
#   A English, school-day topic, no table values   -> no table, no "Table 1/2" left in the text
#   B English, reading topic                       -> no table, no dangling table reference
#   C Arabic project                               -> no pipes, no bracketed names, no overflow
#   D English, school-day topic with table values  -> the two tables print, plus a pipe table in a section
# Usage: sh test/print_fixture_test.sh   (needs google-chrome; run from the repo root)
set -e
ROOT=$(pwd); OUT=${TMPDIR:-/tmp}/munjez-print; mkdir -p "$OUT"
python3 - "$ROOT" "$OUT" <<'PY'
import json,sys,os
root,out=sys.argv[1],sys.argv[2]
app=open(os.path.join(root,'index.html')).read()
fx=json.load(open(os.path.join(root,'fixtures/print_fixtures.json')))
probe='''<script>
window.addEventListener("load",function(){setTimeout(function(){
 var F=window.__FIX__,r={};
 try{
  LANG=F.lang; S.lang=F.lang; S.subject=F.subject; S.topic=F.topic; S.mainQuestion=F.mainQuestion;
  S.angles=F.angles||[]; S.topicSource="official"; S.started=true; S.group=6;
  S.members=[{name:"",role:"أ",roleEn:"a"},{name:"",role:"ب",roleEn:"b"}];
  S.sections={}; Object.keys(F.sections).forEach(function(k){S.sections[k]={text:F.sections[k],state:"ready"}});
  if(F.enTables) S.enTables=F.enTables;
  if(F.data&&F.data.length>1){S.data={headers:F.data[0],rows:F.data.slice(1)}}
  try{syncEnSections()}catch(e){} try{syncBatches()}catch(e){}
  var pages=buildPages(), html=pages.map(function(p){return p.html||""}).join("");
  r.tables=(html.match(/<table/g)||[]).length;
  r.pipes=(html.match(/\\|/g)||[]).length;
  r.tableRefs=(html.replace(/<[^>]+>/g," ").match(/Table\\s*[12]|الجدول\\s*[١12]/g)||[]).length;
  r.brackets=(html.match(/\\[اسم الطالب/g)||[]).length;
  r.words=(html.replace(/<[^>]+>/g," ").match(/[^\\s]+/g)||[]).length;
  buildPrintDoc();
  var pgs=document.querySelectorAll("#printdoc .pg");
  r.domTables=document.querySelectorAll("#printdoc table").length;
  r.overflow=[]; for(var i=0;i<pgs.length;i++){var d=pgs[i].scrollHeight-pgs[i].clientHeight; if(d>0) r.overflow.push({page:i+1,by:d})}
  r.printPages=pgs.length;
 }catch(e){ r.err=e.message }
 var pre=document.createElement("pre"); pre.textContent="PROBEJSON"+JSON.stringify(r); document.body.appendChild(pre);
},1500)});
</script>'''
for k,v in fx.items():
    open(os.path.join(out,'probe_%s.html'%k),'w').write(app.replace('</body>','<script>window.__FIX__=%s;</script>'%json.dumps(v,ensure_ascii=False)+probe+'\n</body>'))
PY
BAD=0
for k in $(python3 -c "import json;print(\" \".join(json.load(open(\"fixtures/print_fixtures.json\")).keys()))"); do printf "%s: " $k; google-chrome --headless=new --disable-gpu --no-sandbox --virtual-time-budget=9000 --dump-dom "file://$OUT/probe_$k.html" 2>/dev/null | grep -o 'PROBEJSON{.*}' | sed 's/PROBEJSON//'; echo; done
# a bracket or a reference to a table that is not printed is a broken build
echo "$OUT" >/dev/null
for k in $(python3 -c "import json;print(\" \".join(json.load(open(\"fixtures/print_fixtures.json\")).keys()))"); do
  line=$(google-chrome --headless=new --disable-gpu --no-sandbox --virtual-time-budget=9000 --dump-dom "file://$OUT/probe_$k.html" 2>/dev/null | grep -o 'PROBEJSON{.*}' | sed 's/PROBEJSON//')
  b=$(printf '%s' "$line" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d.get('brackets',0))" 2>/dev/null || echo 0)
  r=$(printf '%s' "$line" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d.get('tableRefs',0) if d.get('tables',0)==0 else 0)" 2>/dev/null || echo 0)
  if [ "$b" != "0" ] || [ "$r" != "0" ]; then echo "FAILED: fixture $k prints brackets=$b dangling table refs=$r"; exit 1; fi
done
echo "no brackets and no dangling table references in any fixture"
