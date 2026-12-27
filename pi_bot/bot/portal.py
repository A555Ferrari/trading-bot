"""Eine Webseite fuer alle Strategien (nur Ansicht, kein Notstopp, keine Schreibaktionen).

Auswahl per Dropdown (Uebersicht + Strategie 1/2/3), Zusammenfassung in einfacher Sprache,
Kurs-Diagramm (Kerzen oder Linie) mit Tag / Woche / Monat / Alle.

Die Zahlen kommen aus den vorhandenen Dashboard-Apps der Strategien (gleiche Datenbanken, gleiche Logik),
die hier in EINEM Prozess laufen. Das spart auf dem Pi 1 Arbeitsspeicher gegenueber drei Share-Diensten.
Kursdaten: oeffentliche Bybit-Kerzen, zwischengespeichert. Start: python -m bot.portal (PORTAL_HOST/PORTAL_PORT).
"""
from __future__ import annotations

import os
import threading
import time

from flask import Flask, Response, abort, jsonify, request

from . import dashboard as D
from .execution import Feed
from .main import load_config

STRATS = [("a", "Strategie 1"), ("e", "Strategie 2"), ("s3", "Strategie 3"), ("s4", "Strategie 4")]
# Zeitraum -> (Kerzenintervall, Anzahl Kerzen, Cache-Sekunden)
RANGES = {"day": ("15", 96, 120), "week": ("60", 168, 300), "month": ("240", 180, 900), "all": ("D", 730, 3600)}
PROXY = {"trades", "decisions", "market", "equity"}


def build_app(strategies: list | None = None) -> Flask:
    """strategies: Liste (id, label, cfg) - fuer Tests; sonst variants/<id>.yaml (fehlende werden uebersprungen)."""
    os.environ["DASHBOARD_READONLY"] = "1"            # die eingebetteten Apps koennen nichts schreiben
    clients, cfgs, labels = {}, {}, {}
    if strategies is None:
        strategies = []
        for sid, label in STRATS:
            path = os.path.join("variants", f"{sid}.yaml")
            if os.path.exists(path):
                strategies.append((sid, label, load_config(path)))
    for sid, label, cfg in strategies:
        os.environ["BOT_CONFIG"] = f"variants/{sid}.yaml"      # create_app leitet das Label aus dem Dateinamen ab
        clients[sid] = D.create_app(cfg).test_client()
        cfgs[sid], labels[sid] = cfg, label

    symbols = sorted({s for c in cfgs.values() for s in (c.get("symbols") or [])})
    app = Flask(__name__)
    lock = threading.Lock()
    candles: dict = {}

    def _json(sid: str, what: str, query: str = ""):
        r = clients[sid].get(f"/api/{what}{query}")
        return r.get_json()

    @app.get("/")
    def index():
        return Response(PAGE, mimetype="text/html")

    @app.get("/api/overview")
    def overview():
        out = []
        for sid in clients:
            try:
                s = _json(sid, "status")
            except Exception:
                s = {}
            info = s.get("info") or {}
            base = info.get("capital")
            eq = s.get("equity")
            out.append({"id": sid, "label": labels[sid], "status": s.get("status"), "heartbeat": s.get("heartbeat"),
                        "equity": eq, "capital": base,
                        "pnl_pct": ((eq - base) / base * 100) if eq is not None and base else None,
                        "drawdown_pct": s.get("drawdown_pct"), "n_trades": s.get("n_trades"),
                        "pnl_total": s.get("pnl_total"), "positions": s.get("positions") or [],
                        "since": s.get("since"), "info": info})
        return jsonify(out)

    @app.get("/api/s/<sid>/<what>")
    def proxy(sid, what):
        if sid not in clients or what not in PROXY:
            abort(404)
        return jsonify(_json(sid, what))

    @app.get("/api/candles")
    def get_candles():
        sym, rng = request.args.get("symbol", ""), request.args.get("range", "")
        if sym not in symbols or rng not in RANGES:
            abort(404)
        interval, n, ttl = RANGES[rng]
        key = (sym, rng)
        with lock:                                    # ein Abruf nach dem anderen, schont den Pi und die Boerse
            hit = candles.get(key)
            if not hit or time.time() - hit[0] > ttl:
                try:
                    rows = Feed(interval).closed_candles(sym, n)
                    hit = (time.time(), [[c[0], c[1], c[2], c[3], c[4]] for c in rows])
                    candles[key] = hit
                except Exception:
                    if not hit:
                        return jsonify({"error": "Kursdaten gerade nicht verfuegbar"}), 503
        return jsonify({"candles": hit[1], "interval": interval})

    return app


PAGE = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper-Trading Bots</title>
<style>
:root{--bg:#fff;--fg:#14171f;--mute:#667085;--line:#e4e7ec;--card:#f6f7f9;--win:#12805c;--loss:#c0382b;--acc:#3453d6}
@media(prefers-color-scheme:dark){:root{--bg:#0e1117;--fg:#e8eaf0;--mute:#98a2b3;--line:#262c38;--card:#161b24;--win:#3ecf9a;--loss:#ff7a6b;--acc:#8ea2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:980px;margin:0 auto;padding:16px}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;margin-bottom:8px}
h1{font-size:1.35rem;margin:0}h2{font-size:1.05rem;margin:24px 0 8px}
.sub,.note,.mute{color:var(--mute)}.note{font-size:.9rem;margin:6px 0}
select,button{font:inherit;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
select{min-width:240px;font-weight:600}button{cursor:pointer}button[aria-pressed=true]{background:var(--acc);color:#fff;border-color:var(--acc)}
.bar{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:10px 0}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:10px 0}
.facts div{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.facts dt{font-size:.8rem;color:var(--mute)}.facts dd{margin:0;font-size:1.25rem;font-weight:650}
.win{color:var(--win)}.loss{color:var(--loss)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap}th{color:var(--mute);font-weight:600}
td.n,th.n{text-align:right}tr.click{cursor:pointer}tr.click:hover{background:var(--card)}
td.wrap{white-space:normal;min-width:220px}
svg.ch{width:100%;height:auto;display:block;background:var(--card);border:1px solid var(--line);border-radius:12px;touch-action:pan-y}
svg text{fill:var(--mute);font-size:11px}.grid{stroke:var(--line);stroke-width:1}
.up{stroke:var(--win);fill:var(--win)}.dn{stroke:var(--loss);fill:var(--loss)}.ln{stroke:var(--acc);fill:none;stroke-width:1.8}
.base{stroke:var(--mute);stroke-dasharray:4 4;stroke-width:1}.mb{fill:var(--win)}.ms{fill:var(--loss)}
.tip{min-height:1.4em;font-size:.85rem;color:var(--mute);margin:4px 0}
ul.sum{padding-left:20px;margin:6px 0}ul.sum li{margin:5px 0}
.err{background:#fde8e6;color:#8a1f14;border-radius:8px;padding:8px 12px;margin:8px 0}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--mute);margin-right:6px}.dot.ok{background:var(--win)}.dot.bad{background:var(--loss)}
</style></head><body><main>
<header><div><h1>Paper-Trading Bots</h1><div class="sub">Nur Ansicht. Alles ist Spielgeld, es wird nichts gekauft.</div></div>
<label>Ansicht <select id="sel" aria-label="Strategie wählen"></select></label></header>
<div id="err" class="err" hidden></div>
<div id="view"><p class="mute">Lade Daten …</p></div>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const nf=(v,d=2)=>v==null||isNaN(v)?'–':Number(v).toLocaleString('de-CH',{minimumFractionDigits:d,maximumFractionDigits:d});
const sg=(v,d=2)=>v==null||isNaN(v)?'–':(v>0?'+':v<0?'−':'')+nf(Math.abs(v),d);
const cls=v=>v>0?'win':v<0?'loss':'';
const coin=s=>String(s).replace(/USDT$/,'');
const dm=new Intl.DateTimeFormat('de-CH',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
const dd=new Intl.DateTimeFormat('de-CH',{day:'2-digit',month:'2-digit'});
const dy=new Intl.DateTimeFormat('de-CH',{month:'2-digit',year:'2-digit'});
const tm=new Intl.DateTimeFormat('de-CH',{hour:'2-digit',minute:'2-digit'});
const jget=async u=>{const r=await fetch(u,{cache:'no-store'});if(!r.ok)throw new Error(u+' '+r.status);return r.json()};
const RANGES=[['day','Tag'],['week','Woche'],['month','Monat'],['all','Alle']];
let OV=[],cur='all',symSel=null,range='week',ctype='candle',busy=false;
const CACHE={};

function idea(i){
  if(i.strategy==='dip_buy'&&i.tp_pct)return{kind:'Dip-Käufer mit Gewinnziel',text:'Fällt ein Coin innerhalb von '+(i.dip_bars||3)+' Stunden um mindestens '+nf(i.dip_pct||5,0)+' %, kauft der Bot. Er verkauft, sobald der Kurs '+nf(i.tp_pct,0)+' % über dem Einkauf liegt, spätestens aber nach '+(i.hold_bars||72)+' Stunden. Es gibt keinen Stop: Im Test brachte ein Stop nichts. Nur die Notbremse schützt vor einem grossen Verlust.'};
  if(i.strategy==='dip_buy')return{kind:'Dip-Käufer',text:'Fällt ein Coin innerhalb von '+(i.dip_bars||3)+' Stunden um mindestens '+nf(i.dip_pct||5,0)+' %, kauft der Bot. Nach '+(i.hold_bars||24)+' Stunden verkauft er wieder, egal was der Kurs macht. Es gibt keinen Stop. Nur die Notbremse schützt vor einem grossen Verlust.'};
  return{kind:'Trendfolger',text:'Der Bot kauft, wenn der kurze Durchschnitt ('+(i.n_in||10)+' Kerzen) den langen ('+(i.n_out||100)+' Kerzen) von unten kreuzt, also wenn ein Aufwärtstrend beginnt. Er verkauft bei der Gegenkreuzung oder am Stop. Eine Kerze dauert '+nf(i.interval_h||4,0)+' Stunden, darum kann es Tage dauern, bis er kauft.'};
}
function state(o){
  const t=o.heartbeat?(Date.now()-o.heartbeat)/6e4:null;
  if(t==null)return{k:'',t:'noch nicht gestartet'};
  if(t>10)return{k:'bad',t:'keine Antwort seit '+Math.round(t)+' Min.'};
  const s=String(o.status||'');
  return{k:/KILL|stopped/i.test(s)?'bad':'ok',t:s||'läuft'};
}
function posText(o){const n=(o.positions||[]).length;return n?n+' offen ('+o.positions.map(p=>coin(p.symbol)).join(', ')+')':'keine offen'}

/* ---------- Diagramm ---------- */
function plot(el,P){
  const W=720,H=320,L=58,R=10,T=10,B=26,n=P.t.length;
  if(!n){el.setAttribute('viewBox','0 0 '+W+' '+H);el.innerHTML='<text x="'+W/2+'" y="'+H/2+'" text-anchor="middle">Keine Daten</text>';el._P=null;return}
  const cd=P.kind==='candle';let lo=Infinity,hi=-Infinity;
  for(let k=0;k<n;k++){const a=cd?P.l[k]:P.c[k],b=cd?P.h[k]:P.c[k];if(a<lo)lo=a;if(b>hi)hi=b}
  if(P.base!=null){lo=Math.min(lo,P.base);hi=Math.max(hi,P.base)}
  if(hi===lo){hi+=1;lo-=1}const pad=(hi-lo)*.06;lo-=pad;hi+=pad;
  const x=k=>L+(n===1?(W-L-R)/2:k*(W-L-R)/(n-1)),y=v=>T+(hi-v)*(H-T-B)/(hi-lo);
  const dec=hi>=1000?0:hi>=10?2:4;let s='';
  for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4,yy=y(v);s+='<line class="grid" x1="'+L+'" x2="'+(W-R)+'" y1="'+yy+'" y2="'+yy+'"/><text x="'+(L-6)+'" y="'+(yy+4)+'" text-anchor="end">'+nf(v,dec)+'</text>'}
  for(let i=0;i<=3;i++){const k=Math.round(i*(n-1)/3);s+='<text x="'+x(k)+'" y="'+(H-8)+'" text-anchor="'+(i==0?'start':i==3?'end':'middle')+'">'+P.xf(P.t[k])+'</text>'}
  if(P.base!=null)s+='<line class="base" x1="'+L+'" x2="'+(W-R)+'" y1="'+y(P.base)+'" y2="'+y(P.base)+'"/>';
  if(cd){const bw=Math.max(1.2,(W-L-R)/n*.7);
    for(let k=0;k<n;k++){const up=P.c[k]>=P.o[k],c=up?'up':'dn',yo=y(P.o[k]),yc=y(P.c[k]);
      s+='<line class="'+c+'" x1="'+x(k)+'" x2="'+x(k)+'" y1="'+y(P.h[k])+'" y2="'+y(P.l[k])+'"/><rect class="'+c+'" x="'+(x(k)-bw/2)+'" y="'+Math.min(yo,yc)+'" width="'+bw+'" height="'+Math.max(1,Math.abs(yc-yo))+'"/>'}
  }else{s+='<polyline class="ln" points="'+P.c.map((v,k)=>x(k).toFixed(1)+','+y(v).toFixed(1)).join(' ')+'"/>'}
  const step=n>1?P.t[1]-P.t[0]:0;
  (P.m||[]).forEach(m=>{if(m.t<P.t[0]-step||m.t>P.t[n-1]+step)return;let a=0,b=n-1;while(a<b){const c=(a+b)>>1;P.t[c]<m.t-step+1?a=c+1:b=c}
    const xx=x(a),yy=y(m.p);s+=m.k==='b'?'<path class="mb" d="M'+xx+' '+(yy-2)+' l-6 11 h12z"><title>Kauf</title></path>':'<path class="ms" d="M'+xx+' '+(yy+2)+' l-6 -11 h12z"><title>Verkauf</title></path>'});
  s+='<line id="'+el.id+'x" class="grid" x1="0" x2="0" y1="'+T+'" y2="'+(H-B)+'" style="display:none"/>';
  el.setAttribute('viewBox','0 0 '+W+' '+H);el.innerHTML=s;el._P=P;el._g={W,L,R,n,x};
  const tip=$(el.id+'t'),vl=$(el.id+'x');
  const mv=e=>{const r=el.getBoundingClientRect(),px=(e.clientX-r.left)/r.width*W;let k=Math.round((px-L)/((W-L-R)/Math.max(1,n-1)));k=Math.max(0,Math.min(n-1,k));
    vl.setAttribute('x1',x(k));vl.setAttribute('x2',x(k));vl.style.display='';
    tip.textContent=dm.format(P.t[k])+(cd?' · Eröffnung '+nf(P.o[k],dec)+' · Hoch '+nf(P.h[k],dec)+' · Tief '+nf(P.l[k],dec)+' · Schluss '+nf(P.c[k],dec):' · '+nf(P.c[k],dec))};
  el.onpointermove=mv;el.onpointerdown=mv;el.onpointerleave=()=>{vl.style.display='none'};
}
const xfOf=r=>r==='day'?t=>tm.format(t):r==='all'?t=>dy.format(t):t=>dd.format(t);

/* ---------- Übersicht ---------- */
function summary(){
  const ok=OV.filter(o=>o.equity!=null);if(!ok.length)return'<p class="mute">Noch keine Daten.</p>';
  const st=ok.reduce((a,o)=>a+(o.capital||0),0),eq=ok.reduce((a,o)=>a+o.equity,0),nt=ok.reduce((a,o)=>a+(o.n_trades||0),0),np=ok.reduce((a,o)=>a+(o.positions||[]).length,0);
  const best=[...ok].sort((a,b)=>(b.pnl_pct||0)-(a.pnl_pct||0));
  let h='<ul class="sum"><li>Zusammen haben die '+ok.length+' Bots <b>'+nf(eq)+' USDT</b> von '+nf(st,0)+' USDT Startkapital (<b class="'+cls(eq-st)+'">'+sg((eq-st)/st*100,1)+' %</b>).</li>';
  h+='<li>Bisher '+nt+' abgeschlossene Trades, aktuell '+np+' offene Position'+(np==1?'':'en')+'.</li>';
  if(nt>0&&best.length>1)h+='<li>Vorne liegt '+esc(best[0].label)+' ('+sg(best[0].pnl_pct,1)+' %), hinten '+esc(best[best.length-1].label)+' ('+sg(best[best.length-1].pnl_pct,1)+' %).</li>';
  else h+='<li>Noch zu früh für einen Vergleich: Die Bots kaufen nur bei einem klaren Signal und warten dazwischen.</li>';
  ok.forEach(o=>{const i=idea(o.info),n=(o.positions||[]).length;
    h+='<li><b>'+esc(o.label)+'</b> ('+i.kind+', '+(o.info.symbols||[]).map(coin).join('/')+'): '+(n?'hat '+n+' Position'+(n==1?'':'en')+' offen':'wartet auf ein Kaufsignal')+', Konto '+nf(o.equity)+' USDT.</li>'});
  const bad=OV.filter(o=>state(o).k==='bad');if(bad.length)h+='<li class="loss">Achtung: '+bad.map(o=>esc(o.label)).join(', ')+' meldet ein Problem.</li>';
  return h+'</ul>';
}
function viewAll(){
  let h='<h2>Zusammenfassung</h2><div class="card">'+summary()+'</div>';
  h+='<h2>Alle Strategien</h2><div class="scroll"><table><thead><tr><th>Strategie</th><th>Art</th><th class="n">Konto (USDT)</th><th class="n">Seit Start</th><th class="n">Trades</th><th>Positionen</th><th>Status</th></tr></thead><tbody>'+
   OV.map(o=>{const s=state(o);return'<tr class="click" data-id="'+esc(o.id)+'" tabindex="0"><td><b>'+esc(o.label)+'</b></td><td>'+idea(o.info).kind+'</td><td class="n">'+nf(o.equity)+'</td><td class="n '+cls(o.pnl_pct)+'">'+sg(o.pnl_pct,1)+' %</td><td class="n">'+(o.n_trades==null?'–':o.n_trades)+'</td><td>'+esc(posText(o))+'</td><td><span class="dot '+s.k+'"></span>'+esc(s.t)+'</td></tr>'}).join('')+'</tbody></table></div>';
  h+='<p class="note">Zeile antippen oder oben im Menü eine Strategie wählen, dann siehst du Kurse, Trades und Details.</p>';
  h+='<h2>So funktionieren die Strategien</h2>'+OV.map(o=>'<div class="card"><b>'+esc(o.label)+' – '+idea(o.info).kind+'</b><br>'+esc(idea(o.info).text)+'</div>').join('');
  h+='<p class="note">Das ist ein Test mit Spielgeld. Gewinne im Test sind keine Garantie, dass es mit echtem Geld auch klappt.</p>';
  $('view').innerHTML=h;
  $('view').querySelectorAll('tr.click').forEach(r=>{const go=()=>{location.hash=r.dataset.id};r.onclick=go;r.onkeydown=e=>{if(e.key==='Enter')go()}});
}

/* ---------- Einzelne Strategie ---------- */
async function viewOne(id){
  const o=OV.find(x=>x.id===id);if(!o){$('view').innerHTML='<p class="mute">Strategie nicht gefunden.</p>';return}
  const i=o.info||{},s=state(o),syms=i.symbols||[];if(!symSel||!syms.includes(symSel))symSel=syms[0];
  let h='<p class="state"><span class="dot '+s.k+'"></span>'+esc(s.t)+' · '+esc(idea(i).kind)+'</p><p class="note">'+esc(idea(i).text)+'</p>';
  h+='<dl class="facts"><div><dt>Konto</dt><dd>'+nf(o.equity)+' USDT</dd></div><div><dt>Seit Start</dt><dd class="'+cls(o.pnl_pct)+'">'+sg(o.pnl_pct,1)+' %</dd></div><div><dt>Verlust vom Höchststand</dt><dd>'+nf(o.drawdown_pct,1)+' %'+(i.kill_pct?' <span class="mute" style="font-size:.8rem">von '+nf(i.kill_pct,0)+'</span>':'')+'</dd></div><div><dt>Trades</dt><dd>'+(o.n_trades==null?'–':o.n_trades)+'</dd></div></dl>';
  h+='<h2>Kurse</h2><div class="bar" id="coins">'+syms.map(c=>'<button data-c="'+esc(c)+'" aria-pressed="'+(c===symSel)+'">'+esc(coin(c))+'</button>').join('')+'</div>'+
   '<div class="bar" id="rng">'+RANGES.map(r=>'<button data-r="'+r[0]+'" aria-pressed="'+(r[0]===range)+'">'+r[1]+'</button>').join('')+
   '<span style="flex:1"></span><button data-t="candle" aria-pressed="'+(ctype==='candle')+'">Kerzen</button><button data-t="line" aria-pressed="'+(ctype==='line')+'">Linie</button></div>'+
   '<svg id="pc" class="ch" role="img" aria-label="Kursverlauf"></svg><div id="pct" class="tip"></div><p class="note" id="pcn"></p>';
  h+='<h2>Kontostand</h2><svg id="ec" class="ch" role="img" aria-label="Kontostand im Zeitverlauf"></svg><div id="ect" class="tip"></div>';
  h+='<h2>Offene Positionen</h2><div id="pos"></div><h2>Marktlage</h2><div id="mk" class="scroll"></div><p id="mkn" class="note"></p>'+
   '<h2>Abgeschlossene Trades</h2><div id="trd" class="scroll"></div><h2>Was der Bot zuletzt getan hat</h2><ul id="dec" class="sum"></ul>';
  $('view').innerHTML=h;
  $('coins').onclick=e=>{const b=e.target.closest('button');if(b){symSel=b.dataset.c;viewOne(id)}};
  $('rng').onclick=e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.r)range=b.dataset.r;if(b.dataset.t)ctype=b.dataset.t;viewOne(id)};
  const [tr,de,eqs,mk]=await Promise.all([1,2,3,4].map((_,k)=>jget('/api/s/'+id+'/'+['trades','decisions','equity','market'][k]).catch(()=>null)));
  if(cur!==id)return;
  CACHE[id]={tr:tr||[]};
  // Positionen
  const ps=o.positions||[];
  $('pos').innerHTML=ps.length?ps.map(p=>'<div class="card"><b>'+esc(coin(p.symbol))+'</b> · '+nf(p.qty,p.qty<1?4:2)+' Stück zu '+nf(p.entry,p.entry<10?4:2)+' · seit '+dm.format(p.entry_ts)+(i.strategy==='dip_buy'?(i.tp_pct?' · Verkauf bei '+nf(p.entry*(1+i.tp_pct/100),p.entry<10?4:2)+' (+'+nf(i.tp_pct,0)+' %), spätestens '+dm.format(p.entry_ts+(i.hold_bars||72)*(i.interval_h||1)*36e5):' · Verkauf ca. '+dm.format(p.entry_ts+(i.hold_bars||24)*(i.interval_h||1)*36e5)):'')+'</div>').join(''):'<p class="mute">Keine Position offen. Der Bot wartet auf ein Kaufsignal.</p>';
  // Marktlage
  const dip=i.strategy==='dip_buy',dp=i.dip_pct||5;
  $('mk').innerHTML=mk&&mk.coins&&mk.coins.length?'<table><thead><tr><th>Coin</th><th class="n">Kurs (USDT)</th><th class="n">'+(dip?'Veränderung ('+(i.dip_bars||3)+' Std.)':'Abstand der Durchschnitte')+'</th><th>Lage</th></tr></thead><tbody>'+mk.coins.map(m=>{const g=dip?m.chg_pct:m.gap_pct;
    const l=dip?(g<=-dp?'Dip: Kaufsignal.':g<=-dp/2?'Fällt, Kaufsignal rückt näher.':'Kein Dip. Der Bot wartet.'):(g>=0?'Über dem langen Durchschnitt. Wartet auf eine frische Kreuzung.':g>-3?'Nähert sich der Kreuzung.':'Fällt. Noch weit weg von einem Kaufsignal.');
    return'<tr><td>'+esc(coin(m.symbol))+'</td><td class="n">'+nf(m.price,m.price<10?4:2)+'</td><td class="n '+cls(g)+'">'+sg(g,1)+' %</td><td class="wrap">'+l+'</td></tr>'}).join('')+'</tbody></table>':'<p class="mute">Marktdaten werden geladen oder sind gerade nicht verfügbar.</p>';
  $('mkn').textContent='Wird alle 15 Minuten aktualisiert.';
  // Trades
  $('trd').innerHTML=tr&&tr.length?'<table><thead><tr><th>Ausstieg</th><th>Coin</th><th class="n">Einstieg</th><th class="n">Ausstieg</th><th class="n">Ergebnis (USDT)</th><th>Grund</th></tr></thead><tbody>'+tr.map(t=>'<tr><td>'+dm.format(t.exit_ts)+'</td><td>'+esc(coin(t.symbol))+'</td><td class="n">'+nf(t.entry,t.entry<10?4:2)+'</td><td class="n">'+nf(t.exit,t.exit<10?4:2)+'</td><td class="n '+cls(t.pnl)+'">'+sg(t.pnl)+'</td><td>'+esc(t.reason)+'</td></tr>').join('')+'</tbody></table>':'<p class="mute">Noch kein Trade abgeschlossen.</p>';
  $('dec').innerHTML=de&&de.length?de.map(x=>'<li><span class="mute">'+dm.format(x.ts)+'</span> <b>'+esc(x.event)+'</b>'+(x.symbol?' '+esc(coin(x.symbol)):'')+(x.detail?' <span class="mute">'+esc(x.detail)+'</span>':'')+'</li>').join(''):'<li class="mute">Noch keine Einträge.</li>';
  // Kontostand-Diagramm
  const rows=eqs||[];plot($('ec'),{kind:'line',t:rows.map(r=>r.ts),c:rows.map(r=>r.equity),base:i.capital,xf:t=>dm.format(t),m:[]});
  // Kurs-Diagramm
  drawPrice(id,o,tr||[]);
}
async function drawPrice(id,o,trades){
  const key=symSel+'|'+range;let d=null;
  try{d=await jget('/api/candles?symbol='+encodeURIComponent(symSel)+'&range='+range)}catch(e){}
  if(cur!==id||!$('pc'))return;
  if(!d||!d.candles){plot($('pc'),{kind:'line',t:[],c:[]});$('pcn').textContent='Kursdaten gerade nicht verfügbar.';return}
  const c=d.candles,m=[];
  (o.positions||[]).filter(p=>p.symbol===symSel).forEach(p=>m.push({t:p.entry_ts,p:p.entry,k:'b'}));
  trades.filter(t=>t.symbol===symSel).forEach(t=>{m.push({t:t.entry_ts,p:t.entry,k:'b'});m.push({t:t.exit_ts,p:t.exit,k:'s'})});
  plot($('pc'),{kind:ctype,t:c.map(r=>r[0]),o:c.map(r=>r[1]),h:c.map(r=>r[2]),l:c.map(r=>r[3]),c:c.map(r=>r[4]),xf:xfOf(range),m});
  const f={day:'15-Minuten-Kerzen, letzte 24 Stunden',week:'1-Stunden-Kerzen, letzte 7 Tage',month:'4-Stunden-Kerzen, letzte 30 Tage',all:'Tageskerzen, bis zu 2 Jahre'}[range];
  $('pcn').textContent=f+'. Grünes Dreieck = Kauf des Bots, rotes = Verkauf. Bybit Spot, öffentliche Kurse.';
}

/* ---------- Steuerung ---------- */
async function refresh(){
  if(busy)return;busy=true;
  try{OV=await jget('/api/overview');$('err').hidden=true;
    const sel=$('sel');if(!sel.options.length){sel.innerHTML='<option value="all">Übersicht (alle Strategien)</option>'+OV.map(o=>'<option value="'+esc(o.id)+'">'+esc(o.label)+'</option>').join('')}
    sel.value=cur;
    if(cur==='all')viewAll();else await viewOne(cur);
  }catch(e){$('err').textContent='Verbindung zum Pi unterbrochen. Ich versuche es weiter …';$('err').hidden=false}
  busy=false;
}
function route(){const h=location.hash.replace('#','');cur=/^[a-z0-9]+$/.test(h)?h:'all';symSel=null;refresh()}
$('sel').onchange=e=>{location.hash=e.target.value==='all'?'':e.target.value;if(!location.hash)route()};
window.addEventListener('hashchange',route);
route();setInterval(()=>{if(cur==='all'||!document.hidden)refresh()},30000);
</script></body></html>"""


if __name__ == "__main__":
    build_app().run(host=os.getenv("PORTAL_HOST", "127.0.0.1"), port=int(os.getenv("PORTAL_PORT", "8099")))
