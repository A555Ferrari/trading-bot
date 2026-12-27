"""Flask-Dashboard: Schreiberstreifen mit Kontostand, Verlust bis zur Notbremse, Positionen, Trades, Protokoll.

Liest nur die SQLite-DB des Bots. Der Notstopp setzt ein Flag in der DB; der Bot-Prozess schliesst dann alle
Positionen und handelt nicht mehr. Schreibende Aktionen brauchen DASHBOARD_TOKEN (ohne Token: deaktiviert).
Das Dashboard hat KEINE Benutzerverwaltung: nur im eigenen Netz / ueber Tailscale erreichbar machen,
nicht ins offene Internet stellen.

Die Seite wird komplett im Browser gezeichnet (kein Framework, keine externen Dateien). Der Pi liefert nur
HTML und kleine JSON-Antworten. Mit ?demo in der Adresse zeigt die Seite erfundene Demodaten.
"""
from __future__ import annotations

import hmac
import os
import re
import threading
import time

from flask import Flask, jsonify, request

from .db import DB
from .main import load_config

PAGE = r"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Trading-Bot</title><script>(function(){var t=null;try{t=localStorage.getItem('theme')}catch(e){}if(!t)t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';document.documentElement.dataset.theme=t})()</script><style>
:root{--desk:#F3F6FB;--paper:#E6ECF6;--grid:#D0DAEA;--grid2:#AEBDD6;--ink:#0B1220;--mute:#55637A;--win:#1D4ED8;--loss:#D1342B;--pen:#3B82F6;--rule:#D6DFEE;--field:#fff;color-scheme:light}
html[data-theme=dark]{--desk:#080D17;--paper:#0F1828;--grid:#17233B;--grid2:#2A3C60;--ink:#E7EDF9;--mute:#8C9DBB;--win:#5B9BFF;--loss:#FF6B5E;--pen:#8DBBFF;--rule:#1A2640;--field:#0F1828;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--desk);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1040px;margin:0 auto;padding:22px 16px 56px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap}
h1{margin:0;font-size:30px;line-height:1.1;font-weight:650;letter-spacing:-.015em}
.sub{margin:4px 0 0;color:var(--mute)}
.hr{display:flex;gap:8px;align-items:center}.btn{font:inherit;font-size:14px;background:transparent;color:var(--ink);cursor:pointer}
.mode{margin:0;color:var(--mute);font-size:14px;border:1px solid var(--grid2);border-radius:99px;padding:3px 12px}
h2{margin:34px 0 10px;font-size:17px;font-weight:650}
.state{display:flex;gap:10px;align-items:center;margin:14px 0 0;font-size:15px}
.pendot{flex:none;width:11px;height:11px;border-radius:50%;background:var(--mute)}
.pendot.live{background:var(--pen)}.pendot.stale{background:transparent;border:2px dashed var(--mute)}.pendot.dead{background:var(--loss)}
.banner{margin:14px 0 0;padding:9px 14px;border-radius:6px;font-size:14px}
#err{background:var(--paper);color:var(--loss)}#demo{background:var(--paper);color:var(--ink)}
.readout{display:flex;gap:18px 48px;flex-wrap:wrap;align-items:flex-end;margin:22px 0 14px}
.lbl{display:block;color:var(--mute);font-size:14px}
.big{display:inline-block;font-size:clamp(42px,9vw,68px);line-height:1;font-weight:300;letter-spacing:-.03em}
.unit{font-size:18px;color:var(--mute);margin-left:6px}
.delta{display:block;margin-top:4px;font-size:15px}.win{color:var(--win)}.loss{color:var(--loss)}.mute{color:var(--mute)}
.facts{display:flex;gap:6px 30px;flex-wrap:wrap;margin:0}.facts div{min-width:110px}
.facts dt{color:var(--mute);font-size:13px}.facts dd{margin:0;font-size:18px;font-weight:600}
.rangebar{display:flex;gap:6px;margin:0 0 8px}
.rangebar button{font:inherit;font-size:13px;color:var(--ink);background:transparent;border:1px solid var(--grid2);border-radius:99px;padding:3px 12px;cursor:pointer}
.rangebar button[aria-pressed=true]{background:var(--ink);color:var(--desk);border-color:var(--ink)}
button:focus-visible,summary:focus-visible,input:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.sheet{position:relative;background:var(--paper);border:1px solid var(--grid2);border-radius:4px;overflow:hidden}
.sheet svg{display:block;width:100%;height:auto}
.cap{margin:10px 0 4px;font-size:13px;color:var(--mute)}
.gl{stroke:var(--grid);stroke-width:1}.gl2{stroke:var(--grid2);stroke-width:1}
.ax{font-size:11px;fill:var(--mute)}.axl{font-size:11px;fill:var(--mute)}.emp{font-size:14px;fill:var(--mute)}
.base{stroke:var(--ink);stroke-width:1;stroke-dasharray:5 4;opacity:.55}
.trace{fill:none;stroke:var(--ink);stroke-width:1.8;stroke-linejoin:round;stroke-linecap:round}
.xh{stroke:var(--ink);stroke-width:1;opacity:.5}
.ping{transform-box:fill-box;transform-origin:center;animation:ping 2.6s ease-out infinite}
@keyframes ping{from{transform:scale(1);opacity:.55}to{transform:scale(3.2);opacity:0}}
@media (prefers-reduced-motion:reduce){.ping{animation:none;opacity:0}}
.tip{position:absolute;top:8px;pointer-events:none;background:var(--ink);color:var(--desk);font-size:12.5px;line-height:1.35;padding:6px 9px;border-radius:5px;white-space:nowrap}
.cols{display:grid;grid-template-columns:1.5fr 1fr;gap:0 44px}
@media (max-width:760px){.cols{grid-template-columns:1fr}}
.pos{display:grid;grid-template-columns:auto 1fr auto;gap:2px 14px;padding:10px 0;border-bottom:1px solid var(--rule)}
.pos b{font-size:17px}.pos .r{text-align:right}
.empty{margin:0;color:var(--mute)}
.track{position:relative;height:10px;border-radius:99px;background:var(--paper);border:1px solid var(--grid2)}
.track i{position:absolute;left:0;top:0;bottom:0;border-radius:99px;background:var(--win)}
.track i.hot{background:var(--loss)}
.gauge p{margin:8px 0 0}
.note{margin:12px 0 0;color:var(--mute);font-size:14px;max-width:62ch}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px}
th{font-weight:500;color:var(--mute);text-align:left;padding:4px 10px 6px 0;white-space:nowrap}
td{padding:7px 10px 7px 0;border-top:1px solid var(--rule);white-space:nowrap}
.n{text-align:right}th.n{text-align:right}
.feed{list-style:none;margin:0;padding:0;font-size:14px}
.feed li{display:grid;grid-template-columns:96px 1fr;gap:2px 12px;padding:7px 0;border-top:1px solid var(--rule)}
.feed time{color:var(--mute)}.feed .d{color:var(--mute);display:block}
details#ctl{margin-top:40px;border-top:1px solid var(--rule);padding-top:12px}
summary{cursor:pointer;color:var(--mute)}
#ctl input{font:inherit;padding:8px;border-radius:6px;border:1px solid var(--grid2);background:var(--field);color:var(--ink)}
#ctl button{font:inherit;border:0;border-radius:6px;padding:9px 16px;cursor:pointer;background:var(--loss);color:#fff}
#ctl button.sec{background:var(--ink)}
footer{margin-top:36px;color:var(--mute);font-size:13px}
</style></head><body><main>
<p id="err" class="banner" role="status" hidden></p>
<p id="demo" class="banner" role="status" hidden>Demodaten: Diese Zahlen sind erfunden und stammen nicht vom Bot.</p>
<header><div><h1 id="title">Trading-Bot</h1><p id="sub" class="sub"></p></div><div class="hr"><p id="mode" class="mode"></p><button id="th" class="mode btn" type="button">Dunkel</button></div></header>
<p class="state"><span id="pendot" class="pendot"></span><span id="statetxt">Lade Daten …</span></p>
<section class="readout" aria-label="Kontostand">
<div><span class="lbl">Kontostand</span><strong id="eq" class="big">–</strong><span class="unit">USDT</span><span id="eqchf" class="delta mute"></span><span id="eqdelta" class="delta"></span></div>
<dl id="facts" class="facts"></dl></section>
<section aria-label="Verlauf">
<div class="rangebar" role="group" aria-label="Zeitraum"><button data-h="0" aria-pressed="true">Alles</button><button data-h="168" aria-pressed="false">7 Tage</button><button data-h="24" aria-pressed="false">24 Stunden</button></div>
<div id="sheet" class="sheet"><svg id="main" role="img" aria-label="Kontostand im Zeitverlauf"></svg><div id="tip" class="tip" hidden></div></div>
<p class="cap">Verlust vom Höchststand bis zur Notbremse</p>
<div class="sheet"><svg id="dd" role="img" aria-label="Verlust vom Höchststand"></svg></div></section>
<div class="cols">
<section><h2>Offene Positionen</h2><div id="pos"></div></section>
<section><h2>Abstand zur Notbremse</h2><div id="gauge" class="gauge"></div><p id="rule" class="note"></p></section></div>
<section id="expl" hidden><h2>So funktioniert Strategie 3</h2><p class="note">Wenn ein Coin innerhalb von 3 Stunden stark fällt (mindestens 5 %), kauft der Bot ihn «im Ausverkauf». Er wartet dann genau 24 Stunden und verkauft wieder. Die Idee: Nach einem schnellen Absturz erholt sich der Kurs oft ein Stück. Das ist keine Garantie. Manche Käufe verlieren, im Test gewannen etwas mehr als die Hälfte. Es ist nur Spielgeld, der Bot handelt nicht wirklich.</p></section>
<section><h2>Marktlage</h2><div id="mk" class="scroll"></div><p id="mknote" class="note"></p></section>
<section><h2>Kosten und Laufzeit</h2><dl id="costs" class="facts"></dl><p id="costnote" class="note"></p></section>
<section><h2>Abgeschlossene Trades</h2><div id="trd" class="scroll"></div></section>
<section><h2>Was der Bot zuletzt getan hat</h2><ol id="dec" class="feed"></ol></section>
<!--CTL--><details id="ctl"><summary>Notstopp (nur auf diesem Gerät)</summary>
<p class="note">Schliesst alle Positionen und stoppt den Bot. Danach hilft «Notstopp aufheben». Eine ausgelöste Notbremse (maximaler Verlust) setzt nur <code>python -m bot.main --reset-kill</code> zurück.</p>
<p><input id="tok" type="password" placeholder="DASHBOARD_TOKEN" autocomplete="off"> <button onclick="act('panic')">Notstopp auslösen</button> <button class="sec" onclick="act('resume')">Notstopp aufheben</button> <span id="msg" class="note"></span></p></details><!--/CTL-->
<footer id="foot"></footer></main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const f=(x,d=2)=>x==null||isNaN(x)?'–':Number(x).toFixed(d);
const sg=(x,d=2)=>(x>0.0000001?'+':x<-0.0000001?'−':'')+Math.abs(x).toFixed(d);
const fDM=new Intl.DateTimeFormat('de-CH',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
const fHM=new Intl.DateTimeFormat('de-CH',{hour:'2-digit',minute:'2-digit'});
const fHMS=new Intl.DateTimeFormat('de-CH',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
const fD=new Intl.DateTimeFormat('de-CH',{weekday:'short',day:'numeric',month:'numeric'});
const coin=s=>String(s||'').replace(/USDT$/,'');
function rel(ms){const m=Math.floor((Date.now()-ms)/60000);if(m<1)return'gerade eben';if(m<60)return'vor '+m+' Min.';const h=Math.floor(m/60);if(h<48)return'vor '+h+' Std.';return'vor '+Math.floor(h/24)+' Tagen'}
const EV={OPEN:'Position eröffnet',CLOSE:'Position geschlossen',TRAIL:'Stop nachgezogen',SKIP:'Kein Einstieg',CATCHUP:'Verpasste Kerzen nachgeholt',DAILY_LIMIT:'Tageslimit erreicht',KILL_SWITCH:'Notbremse ausgelöst',ERROR:'Fehler',NO_DATA:'Keine Daten',STALE_DATA:'Daten veraltet',MANUAL_STOP:'Notstopp ausgelöst',MANUAL_RESUME:'Notstopp aufgehoben'};
const BAD={ERROR:1,KILL_SWITCH:1,MANUAL_STOP:1,STALE_DATA:1,NO_DATA:1,DAILY_LIMIT:1};
const DEMO=new URLSearchParams(location.search).get('demo');
let S=null,CH=null,MK=null,TR=[],DE=[],RANGE=0,G=null,lastOk=0,tm=null,DEMOALL=null;

/* ---------- Zustand ---------- */
function health(){
 if(!S)return{k:'stale',t:'Lade Daten …'};
 const age=S.heartbeat?Math.floor((Date.now()-S.heartbeat)/60000):null,st=String(S.status||'');
 if(st.startsWith('KILL'))return{k:'dead',t:'Notbremse ausgelöst. Alle Positionen sind geschlossen, der Bot handelt nicht mehr.'};
 if(st.startsWith('stopped'))return{k:'dead',t:'Per Notstopp angehalten. Der Bot handelt nicht, bis der Notstopp aufgehoben wird.'};
 if(age==null)return{k:'stale',t:'Der Bot hat noch keinen Herzschlag gemeldet.'};
 if(age>10)return{k:'stale',t:'Der Bot meldet sich seit '+age+' Min. nicht. Der Stift ist abgehoben.'};
 const hb='Letzter Herzschlag '+rel(S.heartbeat).replace(/\.$/,'');
 if(st.startsWith('pausiert'))return{k:'live',t:'Pausiert '+st.replace('pausiert','')+'. Keine neuen Positionen. '+hb+'.'};
 return{k:'live',t:'Läuft. '+hb+'.'}}

/* ---------- Diagramm ---------- */
function niceTicks(min,max,n){const span=max-min||1,raw=span/n,p=Math.pow(10,Math.floor(Math.log10(raw))),m=raw/p,step=(m<1.5?1:m<3?2:m<7?5:10)*p,t=[];
 let v=Math.floor(min/step)*step;for(let i=0;i<40;i++){t.push(+v.toFixed(8));if(v>=max-1e-9)break;v+=step}return{t,step}}
function timeTicks(t0,t1){const span=t1-t0,out=[];
 if(span<=48*36e5){const s=4*36e5;for(let t=Math.ceil(t0/s)*s;t<=t1;t+=s)out.push([t,fHM.format(t)])}
 else{const sd=span<=15*864e5?1:span<=60*864e5?7:30,d=new Date(t0);d.setHours(0,0,0,0);d.setDate(d.getDate()+1);
  for(;d.getTime()<=t1;d.setDate(d.getDate()+sd))out.push([d.getTime(),fD.format(d)])}
 return out}
function nearest(pts,ts){let lo=0,hi=pts.length-1;while(hi-lo>1){const m=(lo+hi)>>1;pts[m].ts<ts?lo=m:hi=m}return Math.abs(pts[lo].ts-ts)<=Math.abs(pts[hi].ts-ts)?lo:hi}
function drawCharts(){
 const svg=$('main'),dd=$('dd'),W=Math.max(300,Math.round($('sheet').clientWidth||300)),H=W<560?250:330,L=10,R=58,T=16,B=26;
 svg.setAttribute('viewBox','0 0 '+W+' '+H);dd.setAttribute('viewBox','0 0 '+W+' 78');
 const pts=CH?CH.points:[];G=null;
 if(pts.length<2){svg.innerHTML='<text x="'+W/2+'" y="'+H/2+'" text-anchor="middle" class="emp">Die Spur erscheint, sobald der Bot zwei Punkte geschrieben hat (etwa alle 30 Sekunden).</text>';dd.innerHTML='';return}
 const info=(S&&S.info)||{},base=info.capital||pts[0].equity,t0=pts[0].ts,t1=Math.max(pts[pts.length-1].ts,t0+1);
 let lo=Math.min(base,...pts.map(p=>p.equity)),hi=Math.max(base,...pts.map(p=>p.equity));
 const mn=base*0.01;if(hi-lo<mn){const m=(hi+lo)/2;lo=m-mn/2;hi=m+mn/2}
 const nt=niceTicks(lo,hi,4),yLo=nt.t[0],yHi=nt.t[nt.t.length-1],dec=nt.step>=1?0:nt.step>=0.1?1:2;
 const X=ts=>L+(ts-t0)/(t1-t0)*(W-L-R),Y=v=>T+(1-(v-yLo)/(yHi-yLo))*(H-T-B);
 let g='';
 nt.t.forEach(v=>{g+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(v)+'" y2="'+Y(v)+'" class="gl2"/><text x="'+(W-R+8)+'" y="'+(Y(v)+4)+'" class="ax">'+f(v,dec)+'</text>';
  for(let k=1;k<5;k++){const w=v+nt.step*k/5;if(w<yHi)g+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(w)+'" y2="'+Y(w)+'" class="gl"/>'}});
 const tk=timeTicks(t0,t1);let lastLab=-99;
 tk.forEach(([t,lab])=>{const x=X(t);g+='<line x1="'+x+'" x2="'+x+'" y1="'+T+'" y2="'+(H-B)+'" class="gl2" opacity=".55"/>';
  if(x-lastLab>=58&&x>=30&&x<W-R-14){g+='<text x="'+x+'" y="'+(H-8)+'" text-anchor="middle" class="ax">'+lab+'</text>';lastLab=x}});
 const P=pts.map(p=>[X(p.ts),Y(p.equity)]),line='M'+P.map(q=>q[0].toFixed(1)+','+q[1].toFixed(1)).join('L'),yb=Y(base);
 const area=line+'L'+P[P.length-1][0].toFixed(1)+','+yb+'L'+P[0][0].toFixed(1)+','+yb+'Z';
 let s='<defs><clipPath id="cu"><rect x="0" y="0" width="'+W+'" height="'+yb+'"/></clipPath><clipPath id="cd"><rect x="0" y="'+yb+'" width="'+W+'" height="'+(H-yb)+'"/></clipPath></defs>'+g+
  '<path d="'+area+'" fill="var(--win)" fill-opacity=".26" clip-path="url(#cu)"/><path d="'+area+'" fill="var(--loss)" fill-opacity=".26" clip-path="url(#cd)"/>'+
  '<line x1="'+L+'" x2="'+(W-R)+'" y1="'+yb+'" y2="'+yb+'" class="base"/><text x="'+(L+4)+'" y="'+(yb-5)+'" class="axl">Start '+f(base)+'</text>'+
  '<path d="'+line+'" class="trace"/>';
 TR.forEach(t=>{if(t.exit_ts<t0||t.exit_ts>t1)return;const p=pts[nearest(pts,t.exit_ts)];
  s+='<circle cx="'+X(t.exit_ts)+'" cy="'+Y(p.equity)+'" r="4.5" fill="'+(t.pnl>=0?'var(--win)':'var(--loss)')+'" stroke="var(--paper)" stroke-width="1.5"><title>'+esc(coin(t.symbol)+': '+sg(t.pnl)+' USDT, Ausstieg')+'</title></circle>'});
 ((S&&S.positions)||[]).forEach(p=>{if(p.entry_ts<t0||p.entry_ts>t1)return;const q=pts[nearest(pts,p.entry_ts)];
  s+='<circle cx="'+X(p.entry_ts)+'" cy="'+Y(q.equity)+'" r="4.5" fill="var(--paper)" stroke="var(--ink)" stroke-width="1.6"><title>'+esc(coin(p.symbol)+': Einstieg')+'</title></circle>'});
 const e=P[P.length-1],h=health();
 if(h.k==='live')s+='<circle cx="'+e[0]+'" cy="'+e[1]+'" r="5" fill="var(--pen)" class="ping"/><circle cx="'+e[0]+'" cy="'+e[1]+'" r="5" fill="var(--pen)"/>';
 else if(h.k==='stale')s+='<circle cx="'+e[0]+'" cy="'+e[1]+'" r="5.5" fill="var(--paper)" stroke="var(--mute)" stroke-width="2" stroke-dasharray="3 2"/>';
 else s+='<path d="M'+(e[0]-5)+','+(e[1]-5)+'l10,10m0,-10l-10,10" stroke="var(--loss)" stroke-width="2.4" stroke-linecap="round"/>';
 s+='<line id="xh" class="xh" y1="'+T+'" y2="'+(H-B)+'" style="display:none"/><circle id="xd" r="4" fill="var(--ink)" style="display:none"/>';
 svg.innerHTML=s;
 G={W,H,L,R,T,B,t0,t1,pts,X,Y,base};
 /* Verlust vom Hoechststand */
 const kill=info.kill_pct||null;let pk=CH.peak_before||0;const dds=pts.map(p=>{pk=Math.max(pk,p.equity);return pk?(pk-p.equity)/pk*100:0});
 const dm=kill||Math.max(5,...dds)*1.15,H2=78,T2=8,B2=22,Y2=v=>T2+Math.min(v,dm)/dm*(H2-T2-B2);
 const dl='M'+pts.map((p,i)=>X(p.ts).toFixed(1)+','+Y2(dds[i]).toFixed(1)).join('L');
 let d2='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+T2+'" y2="'+T2+'" class="gl2"/><text x="'+(W-R+8)+'" y="'+(T2+4)+'" class="ax">0 %</text>'+
  '<path d="'+dl+'L'+X(pts[pts.length-1].ts).toFixed(1)+','+T2+'L'+X(pts[0].ts).toFixed(1)+','+T2+'Z" fill="var(--loss)" fill-opacity=".26"/><path d="'+dl+'" fill="none" stroke="var(--loss)" stroke-width="1.6" stroke-linejoin="round"/>';
 if(kill)d2+='<line x1="'+L+'" x2="'+(W-R)+'" y1="'+Y2(dm)+'" y2="'+Y2(dm)+'" class="base"/><text x="'+(W-R+8)+'" y="'+(Y2(dm)+4)+'" class="ax">'+f(kill,0)+' %</text><text x="'+(L+4)+'" y="'+(Y2(dm)-5)+'" class="axl">Notbremse</text>';
 dd.innerHTML=d2}
function hover(e){
 if(!G)return;const svg=$('main'),r=svg.getBoundingClientRect(),x=(e.clientX-r.left)*(G.W/r.width),tip=$('tip');
 if(x<G.L||x>G.W-G.R){hideTip();return}
 const ts=G.t0+(x-G.L)/(G.W-G.L-G.R)*(G.t1-G.t0),p=G.pts[nearest(G.pts,ts)],px=G.X(p.ts),py=G.Y(p.equity),d=p.equity-G.base;
 const xh=$('xh'),xd=$('xd');xh.setAttribute('x1',px);xh.setAttribute('x2',px);xh.style.display='';xd.setAttribute('cx',px);xd.setAttribute('cy',py);xd.style.display='';
 tip.hidden=false;tip.innerHTML=fDM.format(p.ts)+'<br><b>'+f(p.equity)+' USDT</b> ('+sg(d)+')';
 const w=$('sheet').clientWidth,left=px*(r.width/G.W)+14;tip.style.left=Math.min(left,w-tip.offsetWidth-6)+'px'}
function hideTip(){$('tip').hidden=true;const a=$('xh'),b=$('xd');if(a)a.style.display='none';if(b)b.style.display='none'}

/* ---------- Seite ---------- */
function table(head,rows,num){return '<table><thead><tr>'+head.map((h,i)=>'<th class="'+(num.includes(i)?'n':'')+'">'+h+'</th>').join('')+'</tr></thead><tbody>'+
 rows.map(r=>'<tr>'+r.map((c,i)=>'<td class="'+(num.includes(i)?'n':'')+'">'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table>'}
function render(){
 if(!S)return;const info=S.info||{},h=health();
 $('title').textContent=info.label||'Trading-Bot';
 document.title=(info.label||'Trading-Bot')+(S.equity!=null?' – '+f(S.equity)+' USDT':'');
 const syms=(info.symbols||[]).map(coin);
 const DIP=info.strategy==='dip_buy';$('expl').hidden=!DIP;
 $('sub').textContent=DIP?('Dip-Käufer mit '+syms.join(', ')+'. Kauft nach einem schnellen Kursfall, verkauft nach '+(info.hold_bars||24)+' Stunden.'):syms.length?('Trendfolger mit '+syms.join(', ')+(info.risk_pct!=null?'. Risiko pro Trade: '+f(info.risk_pct,0===info.risk_pct%1?0:1)+' % vom Konto.':'')):'';
 $('mode').textContent=S.mode==='paper'?'Paper-Modus, Spielgeld':'Modus: '+S.mode;
 $('pendot').className='pendot '+h.k;$('statetxt').textContent=h.t;
 const base=info.capital||(CH&&CH.points[0]&&CH.points[0].equity)||S.equity,d=(S.equity||0)-(base||0),pct=base?d/base*100:0;
 $('eq').textContent=f(S.equity);
 const rt=(S.costs&&S.costs.chf_per_usdt)||.89;$('eqchf').textContent=S.equity==null?'':'≈ '+f(S.equity*rt)+' CHF (fester Kurs: 1 USDT = '+f(rt,2)+' CHF, '+sg(d*rt)+' CHF seit Start)';
 $('eqdelta').className='delta '+(d>0?'win':d<0?'loss':'mute');
 $('eqdelta').textContent=S.equity==null?'':sg(d)+' USDT ('+sg(pct,1)+' %) seit Start mit '+f(base,0)+' USDT';
 const wr=TR.length?Math.round(TR.filter(t=>t.pnl>0).length/TR.length*100):null,np=(S.positions||[]).length;
 $('facts').innerHTML=[['Verlust vom Höchststand',f(S.drawdown_pct,1)+' %'],['Trades',S.n_trades+(wr==null?'':' ('+wr+' % im Plus)')],['Gewinn und Verlust',sg(S.pnl_total)+' USDT'],['Offene Positionen',np]]
  .map(a=>'<div><dt>'+a[0]+'</dt><dd>'+a[1]+'</dd></div>').join('');
 $('pos').innerHTML=np?S.positions.map(p=>{const risk=(p.entry-p.sl)*p.qty;
  return '<div class="pos"><b>'+esc(coin(p.symbol))+'</b><span>'+f(p.qty,p.qty<1?4:2)+' Stück zu '+f(p.entry)+'</span><span class="r mute">seit '+rel(p.entry_ts).replace('vor ','')+'</span>'+
   '<span></span>'+(DIP?'<span class="mute">Verkauf '+fDM.format(p.entry_ts+(info.hold_bars||24)*(info.interval_h||1)*36e5)+'</span><span class="r mute">kein Stop</span>':'<span class="mute">Stop bei '+f(p.sl)+'</span><span class="r loss">'+sg(-Math.abs(risk))+' USDT bei Stop</span>')+(np===1&&S.unrealized!=null?'<span></span><span class="mute">Jetzt bei '+f(S.mkt_value/p.qty)+'</span><span class="r '+(S.unrealized>=0?'win':'loss')+'"><b>'+sg(S.unrealized)+' USDT jetzt</b></span>':'')+'</div>'}).join('')+(np>1&&S.unrealized!=null?'<p class="note">Alle offenen zusammen: <b class="'+(S.unrealized>=0?'win':'loss')+'">'+sg(S.unrealized)+' USDT</b> (aktueller Wert minus Einstieg, ohne Verkaufsgebühr).</p>':''):
  '<p class="empty">Keine Position offen. Der Bot wartet auf ein Kaufsignal.'+(DIP?' Das ist ein Kursfall von '+f(info.dip_pct||5,0)+' % in '+(info.dip_bars||3)+' Stunden, ungefähr einmal pro Woche.':' Bei 4-Stunden-Kerzen kann das Tage dauern.')+'</p>';
 const kill=info.kill_pct,dd=S.drawdown_pct||0;
 $('gauge').innerHTML=kill?'<div class="track" role="img" aria-label="Verlust '+f(dd,1)+' Prozent von '+f(kill,0)+' erlaubt"><i class="'+(dd/kill>.6?'hot':'')+'" style="width:'+Math.min(100,dd/kill*100)+'%"></i></div><p><b>'+f(dd,1)+' %</b> Verlust vom Höchststand. Bei '+f(kill,0)+' % schliesst der Bot alles und stoppt.</p>':'<p class="empty">Keine Notbremse eingestellt.</p>';
 $('rule').textContent=DIP?'Regel: Fällt der Kurs eines Coins innerhalb von '+(info.dip_bars||3)+' Stunden um mindestens '+f(info.dip_pct||5,0)+' %, kauft der Bot. Nach '+(info.hold_bars||24)+' Stunden verkauft er wieder, egal was der Kurs macht. Es gibt keinen Stop. Nur die Notbremse oben schützt vor einem grossen Verlust.':info.strategy==='sma_trend'&&info.n_in?'Regel: Der Bot kauft, wenn der gleitende Durchschnitt (SMA) über '+info.n_in+' Kerzen den über '+info.n_out+' Kerzen nach oben kreuzt. Eine Kerze dauert '+f(info.interval_h,0)+' Stunden. Er verkauft bei der Gegenkreuzung oder am Stop ('+f(info.sl_atr,0)+'× ATR unter dem Einstieg, wird nachgezogen).':'';
 const nI=info.n_in||10,nO=info.n_out||100;
 const dp=info.dip_pct||5;
 $('mk').innerHTML=DIP&&MK&&MK.coins&&MK.coins.length?table(['Coin','Kurs (USDT)','Veränderung ('+(info.dip_bars||3)+' Std.)','Lage'],MK.coins.map(m=>{const g=m.chg_pct;
  return [esc(coin(m.symbol)),f(m.price,m.price<10?4:2),'<span class="'+(g>=0?'win':'loss')+'">'+sg(g,1)+' %</span>',g<=-dp?'Dip: Kaufsignal.':g<=-dp/2?'Fällt, Kaufsignal rückt näher.':'Kein Dip. Der Bot wartet.']}),[1,2]):
 MK&&MK.coins&&MK.coins.length&&!DIP?table(['Coin','Kurs (USDT)','Abstand der Durchschnitte','Lage'],MK.coins.map(m=>{const g=m.gap_pct;
  return [esc(coin(m.symbol)),f(m.price,m.price<10?4:2),'<span class="'+(g>=0?'win':'loss')+'">'+sg(g,1)+' %</span>',g>=0?'Über dem langen Durchschnitt. Der Bot wartet auf eine frische Kreuzung.':g>-3?'Nähert sich der Kreuzung.':'Fällt. Noch weit weg von einem Kaufsignal.']}),[1,2]):'<p class="empty">'+(MK&&MK.loading?'Marktdaten werden geladen …':'Marktdaten gerade nicht verfügbar.')+'</p>';
 $('mknote').textContent=DIP?'Der Bot kauft, wenn der Kurs gegenüber '+(info.dip_bars||3)+' Stunden davor um mindestens '+f(dp,0)+' % gefallen ist. Die Werte werden alle 15 Minuten aktualisiert.':'Der Bot kauft erst, wenn der kurze Durchschnitt ('+nI+' Kerzen) von unten durch den langen ('+nO+' Kerzen) kreuzt. Der Abstand ist kurz minus lang in Prozent. Bei einem Minus gibt es kein Signal. Die Werte werden alle 15 Minuten aktualisiert.';
 const c=S.costs||{},days=S.since?(Date.now()-S.since)/864e5:0,chf=(c.watts||0)/1000*days*24*(c.kwh_price||0),yr=(c.watts||0)/1000*8760*(c.kwh_price||0),pctYr=info.capital?yr/(info.capital*(c.chf_per_usdt||.89))*100:0;
 $('costs').innerHTML=[['Läuft seit',S.since?(days<1?Math.max(1,Math.round(days*24))+' Std.':f(days,1)+' Tage'):'–'],['Gebühren (simuliert)',f(c.fees)+' USDT'],['Slippage (simuliert)',f(c.slip)+' USDT'],['Strom bisher (geschätzt)',f(chf)+' CHF']].map(a=>'<div><dt>'+a[0]+'</dt><dd>'+a[1]+'</dd></div>').join('');
 $('costnote').textContent='Gebühr '+f(c.fee_rate*100,2)+' % und Slippage '+f(c.slip_rate*100,2)+' % pro Kauf und Verkauf sind in jedem Trade schon abgezogen. Strom ist geschätzt, nicht gemessen: '+f(c.watts,1)+' W × '+f(c.kwh_price,2)+' CHF pro kWh ergibt etwa '+f(yr,2)+' CHF im Jahr ('+f(pctYr,1)+' % vom Startkapital).';
 $('trd').innerHTML=TR.length?table(['Ausstieg','Coin','Einstieg','Ausstieg','Ergebnis (USDT)',DIP?'Rendite':'Vielfaches des Risikos','Grund'],TR.map(t=>[fDM.format(t.exit_ts),esc(coin(t.symbol)),f(t.entry),f(t.exit),'<span class="'+(t.pnl>=0?'win':'loss')+'">'+sg(t.pnl)+'</span>',DIP?sg(t.r*100,1)+' %':sg(t.r),esc(t.reason)]),[2,3,4,5]):'<p class="empty">Noch kein Trade abgeschlossen.</p>';
 $('dec').innerHTML=DE.length?DE.map(x=>'<li><time>'+fDM.format(x.ts)+'</time><span><b class="'+(BAD[x.event]?'loss':'')+'">'+esc(EV[x.event]||x.event)+'</b>'+(x.symbol?' '+esc(coin(x.symbol)):'')+(x.detail?'<span class="d">'+esc(x.detail)+'</span>':'')+'</span></li>').join(''):'<li><span class="empty">Noch keine Einträge.</span></li>';
 $('foot').textContent='Aktualisiert um '+fHMS.format(lastOk||Date.now())+'. Die Seite lädt alle 30 Sekunden neu. Hinweis: Paper-Modus, es wird nichts gekauft.';
 drawCharts()}

/* ---------- Daten ---------- */
async function getJSON(u){const r=await fetch(u,{cache:'no-store'});if(!r.ok)throw new Error(r.status);return r.json()}
async function loadAll(){
 try{[S,CH,TR,DE]=await Promise.all([getJSON('api/status'),getJSON('api/chart?h='+RANGE),getJSON('api/trades'),getJSON('api/decisions')]);lastOk=Date.now();$('err').hidden=true;getJSON('api/market').then(m=>{MK=m;render()}).catch(()=>{})}
 catch(e){if(!S){$('statetxt').textContent='Noch keine Verbindung zum Dashboard auf dem Pi. Die Seite versucht es automatisch weiter.'}else{$('err').hidden=false;$('err').textContent='Keine Verbindung zum Pi. Angezeigt sind die Daten von '+fHM.format(lastOk)+'.'}}
 render()}
function schedule(){clearTimeout(tm);tm=setTimeout(async()=>{if(!document.hidden)await loadAll();schedule()},30000)}

/* ---------- Demodaten (nur mit ?demo) ---------- */
function demoBuild(kind){
 let s=7;const rnd=()=>{s|=0;s=s+0x6D2B79F5|0;let t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296};
 const now=Date.now(),n=620,t0=now-9*864e5,cap=280,pts=[];let eq=cap;
 for(let i=0;i<n;i++){const ts=t0+i*(now-t0)/(n-1);eq*=1+(rnd()-0.465)*0.0042;if(i>380&&i<450)eq*=0.9985;pts.push({ts,equity:eq})}
 const trades=[[120,'BTCUSDT'],[210,'ETHUSDT'],[300,'SOLUSDT'],[372,'XRPUSDT'],[455,'BNBUSDT'],[540,'ETHUSDT']].map(([i,sy])=>{const pnl=pts[i].equity-pts[i-14].equity;
  return{symbol:sy,exit_ts:pts[i].ts,entry_ts:pts[i-14].ts,entry:100,exit:100+pnl,pnl,r:pnl/6,reason:pnl>=0?'Gegenkreuzung':'Stop'}}).reverse();
 let pk=0;pts.forEach(p=>pk=Math.max(pk,p.equity));const last=pts[n-1].equity,st=kind==='kill'?'KILL-SWITCH':'laeuft';
 const status={status:st,mode:'paper',heartbeat:kind==='stale'?now-47*60000:now-70000,equity:last,drawdown_pct:(pk-last)/pk*100,n_trades:trades.length,pnl_total:trades.reduce((a,t)=>a+t.pnl,0),
  positions:[{symbol:'SOLUSDT',side:'long',qty:0.9,entry:150,sl:138.5,entry_ts:now-26*36e5}],unrealized:4.05,mkt_value:139.05,manual_stop:false,readonly:true,since:now-9*864e5,costs:{fees:2.14,slip:0.43,fee_rate:.001,slip_rate:.0002,watts:2,kwh_price:.27,chf_per_usdt:.89},
  info:{label:'Strategie 2',strategy:'sma_trend',symbols:['BTCUSDT','ETHUSDT','SOLUSDT','BNBUSDT','XRPUSDT'],capital:cap,risk_pct:3,kill_pct:35,n_in:10,n_out:200,sl_atr:4,interval_h:4}};
 const dec=[['OPEN','SOLUSDT','Kreuzung nach oben, Stop 138.50'],['TRAIL','ETHUSDT','Stop von 2410 auf 2455'],['CATCHUP','','2 verpasste Kerzen nachgeholt'],['SKIP','XRPUSDT','Tageslimit nicht erreicht, aber kein Signal'],['CLOSE','BNBUSDT','Gegenkreuzung']].map((a,i)=>({ts:now-(i*7+2)*36e5,event:a[0],symbol:a[1],detail:a[2]}));
 return{status,pts,trades,dec,pk}}
function demoSlice(){const d=DEMOALL,since=RANGE?Date.now()-RANGE*36e5:0,pts=d.pts.filter(p=>p.ts>=since);
 let pb=0;d.pts.forEach(p=>{if(p.ts<since)pb=Math.max(pb,p.equity)});return{points:pts,peak_before:pb}}
function startDemo(){MK={coins:[{symbol:'BTCUSDT',price:60190.58,gap_pct:-13.8},{symbol:'ETHUSDT',price:1686.67,gap_pct:-15.3},{symbol:'SOLUSDT',price:70.33,gap_pct:-12.6},{symbol:'BNBUSDT',price:554.64,gap_pct:-1.9},{symbol:'XRPUSDT',price:0.93,gap_pct:0.8}]};DEMOALL=demoBuild(DEMO);S=DEMOALL.status;TR=DEMOALL.trades;DE=DEMOALL.dec;CH=demoSlice();lastOk=Date.now();$('demo').hidden=false;render()}

/* ---------- Start ---------- */
document.querySelectorAll('.rangebar button').forEach(b=>b.onclick=async()=>{RANGE=+b.dataset.h;document.querySelectorAll('.rangebar button').forEach(x=>x.setAttribute('aria-pressed',x===b));
 if(DEMO!==null){CH=demoSlice();render()}else{try{CH=await getJSON('api/chart?h='+RANGE);render()}catch(e){}}});
function themeLabel(){$('th').textContent=document.documentElement.dataset.theme==='dark'?'Hell':'Dunkel'}
$('th').onclick=()=>{const t=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=t;try{localStorage.setItem('theme',t)}catch(e){}themeLabel()};themeLabel();
$('main').addEventListener('pointermove',hover);$('main').addEventListener('pointerleave',hideTip);
let rz=null;addEventListener('resize',()=>{clearTimeout(rz);rz=setTimeout(drawCharts,120)});
/*CTL*/async function act(a){const r=await fetch('api/'+a,{method:'POST',headers:{'X-Token':$('tok').value}});$('msg').textContent=(await r.json()).msg;loadAll()}/*/CTL*/
if(DEMO!==null){startDemo()}else{loadAll();schedule();document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-lastOk>30000)loadAll()})}
</script></body></html>"""

_CTL_HTML = re.compile(r"<!--CTL-->.*?<!--/CTL-->", re.S)
_CTL_JS = re.compile(r"/\*CTL\*/.*?/\*/CTL\*/", re.S)
# Geteilte Ansicht: Notstopp-Block steht gar nicht erst im HTML (nicht nur ausgeblendet).
PAGE_READONLY = _CTL_JS.sub("", _CTL_HTML.sub("", PAGE))


def create_app(cfg: dict | None = None, db: DB | None = None) -> Flask:
    cfg = cfg or load_config(os.getenv("BOT_CONFIG", "config.yaml"))
    db = db or DB(cfg["paths"]["db"])
    app = Flask(__name__)

    readonly = os.getenv("DASHBOARD_READONLY", "") == "1"   # fuer geteilte Ansicht: keine Schreibaktionen, auch nicht mit Token

    def ok_token() -> bool:
        if readonly:
            return False
        tok = os.getenv("DASHBOARD_TOKEN", "")
        return bool(tok) and hmac.compare_digest(request.headers.get("X-Token", ""), tok)

    # Kleiner Zwischenspeicher: mehrere Betrachter lösen nicht mehrfach dieselbe Abfrage auf dem Pi 1 aus.
    cache: dict = {}

    def cached(key, ttl, fn):
        now = time.time()
        hit = cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        val = fn()
        cache[key] = (now, val)
        return val

    stem = os.path.splitext(os.path.basename(os.getenv("BOT_CONFIG", "")))[0]
    label = {"a": "Strategie 1", "e": "Strategie 2", "s3": "Strategie 3", "s4": "Strategie 4"}.get(stem, "Trading-Bot")
    risk = cfg.get("risk") or {}
    sp = (cfg.get("params") or {}).get(cfg.get("strategy"), {}) or {}
    try:
        interval_h = int(cfg.get("interval")) / 60
    except (TypeError, ValueError):
        interval_h = None
    info = {"label": label, "strategy": cfg.get("strategy"), "symbols": list(cfg.get("symbols") or []),
            "capital": cfg.get("capital_usdt"), "risk_pct": risk.get("risk_per_trade_pct"),
            "kill_pct": risk.get("max_drawdown_pct"), "n_in": sp.get("n_in"), "n_out": sp.get("n_out"),
            "sl_atr": sp.get("sl_atr"), "interval_h": interval_h,
            "dip_pct": sp.get("dip_pct"), "dip_bars": sp.get("dip_bars"), "hold_bars": sp.get("hold_bars"), "tp_pct": sp.get("tp_pct")}

    co = cfg.get("costs") or {}

    def _env(name, default):
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return float(default)

    # Strom wird nicht gemessen, nur geschätzt: Pi 1 Modell B braucht etwa 2 W. Mit Messsteckdose kann man POWER_WATTS anpassen.
    costs = {"fee_rate": co.get("taker_fee_spot", 0.001), "slip_rate": co.get("slippage", 0.0002),
             "watts": _env("POWER_WATTS", 2.0), "kwh_price": _env("POWER_CHF_PER_KWH", 0.27),
             "chf_per_usdt": _env("CHF_PER_USDT", 0.89)}
    first = {"ts": None}

    mk = {"ts": 0.0, "data": None, "busy": False}
    n_in, n_out = int(sp.get("n_in") or 10), int(sp.get("n_out") or 100)

    def _market_refresh():
        # Öffentliche Bybit-Kurse, nur lesen. Läuft im Hintergrund, damit die Seite nie darauf warten muss.
        try:
            from .execution import Feed
            feed = Feed(str(cfg.get("interval", "240")))
            out = []
            for sym in info["symbols"]:
                c = [x[4] for x in feed.closed_candles(sym, n_out + 30)]
                if len(c) >= n_out:
                    row = {"symbol": sym, "price": c[-1],
                           "gap_pct": (sum(c[-n_in:]) / n_in / (sum(c[-n_out:]) / n_out) - 1) * 100}
                    if cfg.get("strategy") == "dip_buy":      # Strategie 3: Veraenderung ueber dip_bars Kerzen
                        b = int(info.get("dip_bars") or 3)
                        row["chg_pct"] = (c[-1] / c[-1 - b] - 1) * 100
                    out.append(row)
            mk["data"] = out
        except Exception:
            pass
        finally:
            mk["ts"] = time.time()
            mk["busy"] = False

    peak = {"rowid": 0, "max": 0.0}      # Höchststand fortlaufend nachführen statt jedes Mal die ganze Tabelle zu lesen

    def _status():
        row = db._all("SELECT MAX(rowid) AS r, MAX(equity) AS m FROM equity WHERE rowid > ?", (peak["rowid"],))[0]
        if row["r"] is not None:
            peak["rowid"] = row["r"]
            peak["max"] = max(peak["max"], row["m"] or 0.0)
        last = db._all("SELECT equity FROM equity WHERE rowid = ?", (peak["rowid"],))
        cur = last[0]["equity"] if last else None
        positions = list(db.positions().values())
        cash = db.kv_get("paper_cash")
        mkt = unreal = None
        if cur is not None and cash is not None and positions:     # Paper: Kontostand = Bargeld + Wert der Positionen
            mkt = cur - float(cash)
            unreal = mkt - sum(p["qty"] * p["entry"] for p in positions)
        tr = db._all("SELECT COUNT(*) AS n, COALESCE(SUM(pnl), 0) AS p, COALESCE(SUM((entry + exit) * qty), 0) AS turn FROM trades")[0]
        if first["ts"] is None:
            f0 = db._all("SELECT ts FROM equity ORDER BY rowid LIMIT 1")
            first["ts"] = f0[0]["ts"] if f0 else None
        return {
            "status": db.kv_get("status", "noch nicht gestartet"), "mode": db.kv_get("mode", "-"),
            "heartbeat": db.kv_get("heartbeat"), "equity": cur,
            "drawdown_pct": ((peak["max"] - cur) / peak["max"] * 100) if cur and peak["max"] else 0.0,
            "n_trades": tr["n"], "pnl_total": tr["p"],
            "positions": positions, "unrealized": unreal, "mkt_value": mkt, "manual_stop": bool(db.kv_get("manual_stop")),
            "readonly": readonly, "info": info, "since": first["ts"],
            "costs": dict(costs, fees=tr["turn"] * costs["fee_rate"], slip=tr["turn"] * costs["slip_rate"])}

    def _chart(hours: int):
        last = db._all("SELECT MAX(rowid) AS r, MIN(rowid) AS f FROM equity")[0]
        if not last["r"]:
            return {"points": [], "peak_before": 0.0}
        r0 = last["f"]
        if hours:
            since = int(time.time() * 1000) - hours * 3_600_000
            r0 = db._all("SELECT MIN(rowid) AS r FROM equity WHERE ts >= ?", (since,))[0]["r"] or last["r"]
        k = max(1, (last["r"] - r0 + 1) // 500)           # fuer die Anzeige ausduennen, Anfang und Ende bleiben erhalten
        rows = db._all("SELECT ts, equity FROM equity WHERE rowid >= ? AND (rowid - ?) % ? = 0 ORDER BY rowid",
                       (r0, r0, k))
        tail = db._all("SELECT ts, equity FROM equity WHERE rowid = ?", (last["r"],))
        if tail and (not rows or rows[-1]["ts"] != tail[0]["ts"]):
            rows += tail
        pb = db._all("SELECT MAX(equity) AS m FROM equity WHERE rowid < ?", (r0,))[0]["m"]
        return {"points": rows, "peak_before": pb or 0.0}

    @app.get("/")
    def index():
        return PAGE_READONLY if readonly else PAGE

    @app.get("/api/status")
    def status():
        return jsonify(cached("status", 4, _status))

    @app.get("/api/chart")
    def chart():
        hours = request.args.get("h", "0")
        hours = int(hours) if hours in ("24", "168") else 0
        return jsonify(cached(("chart", hours), 20, lambda: _chart(hours)))

    @app.get("/api/market")
    def market():
        if time.time() - mk["ts"] > 900 and not mk["busy"]:
            mk["busy"] = True
            threading.Thread(target=_market_refresh, daemon=True).start()
        return jsonify({"coins": mk["data"] or [], "loading": mk["busy"] and mk["data"] is None,
                        "n_in": n_in, "n_out": n_out})

    @app.get("/api/equity")
    def equity():
        rows = db.equity_series(3000)
        step = max(1, len(rows) // 600)           # fuer die Anzeige ausduennen
        return jsonify(rows[::step] + ([rows[-1]] if rows and (len(rows) - 1) % step else []))

    @app.get("/api/trades")
    def trades():
        return jsonify(cached("trades", 10, lambda: db.trades(50)))

    @app.get("/api/decisions")
    def decisions():
        return jsonify(cached("decisions", 10, lambda: db.decisions(25)))

    @app.post("/api/panic")
    def panic():
        if not ok_token():
            return jsonify({"msg": "Token falsch, DASHBOARD_TOKEN nicht gesetzt oder Dashboard ist nur Ansicht"}), 403
        db.kv_set("manual_stop", True)
        db.log("MANUAL_STOP", "", "ueber Dashboard ausgeloest")
        cache.clear()
        return jsonify({"msg": "Notstopp gesetzt: der Bot schliesst alle Positionen beim naechsten Durchgang (<=30 s)"})

    @app.post("/api/resume")
    def resume():
        if not ok_token():
            return jsonify({"msg": "Token falsch, DASHBOARD_TOKEN nicht gesetzt oder Dashboard ist nur Ansicht"}), 403
        db.kv_set("manual_stop", False)
        db.log("MANUAL_RESUME", "", "ueber Dashboard aufgehoben")
        cache.clear()
        return jsonify({"msg": "Notstopp aufgehoben"})

    return app


if __name__ == "__main__":
    create_app().run(host=os.getenv("DASHBOARD_HOST", "0.0.0.0"), port=int(os.getenv("DASHBOARD_PORT", "8090")))
