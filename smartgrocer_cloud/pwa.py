"""The owner's installable web app (PWA): one page, works on Android and
iPhone ("Add to Home Screen"), no app store needed."""

MANIFEST = """{"name":"SmartGrocer Owner","short_name":"SmartGrocer","start_url":"/app","display":"standalone",
"background_color":"#f8fafc","theme_color":"#0d9488","icons":[{"src":"/icon.svg","sizes":"any","type":"image/svg+xml"}]}"""

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" rx="20" fill="#0d9488"/>
<path d="M24 34h48l-6 32H30z" fill="none" stroke="#fff" stroke-width="6" stroke-linejoin="round"/>
<circle cx="36" cy="74" r="4" fill="#fff"/><circle cx="62" cy="74" r="4" fill="#fff"/></svg>"""

SW_JS = """const C='sg-owner-v1';
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(['/app','/icon.svg','/manifest.webmanifest']))));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
 if(e.request.method!=='GET')return;
 if(u.pathname.startsWith('/api/')){e.respondWith(fetch(e.request).then(r=>{const k=r.clone();caches.open(C).then(c=>c.put(e.request,k));return r})
   .catch(()=>caches.match(e.request)));return}
 e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request)))});"""

APP_HTML = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SmartGrocer Owner</title><link rel="manifest" href="/manifest.webmanifest"><meta name="theme-color" content="#0d9488">
<link rel="icon" href="/icon.svg"><style>
body{font-family:system-ui,sans-serif;margin:0;background:#f8fafc;color:#0f172a}
header{background:#0d9488;color:#fff;padding:14px 16px;display:flex;justify-content:space-between;align-items:center}
main{padding:12px;max-width:760px;margin:auto}.card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:12px;margin:10px 0}
.big{font-size:26px;font-weight:700}.muted{color:#64748b;font-size:13px}.bar{background:#99f6e4;height:12px;border-radius:4px}
table{width:100%;border-collapse:collapse}td{padding:4px 2px;border-bottom:1px solid #f1f5f9;font-size:14px}
.warn{color:#b45309}.bad{color:#b91c1c}input,select,button{font-size:15px;padding:7px;margin:3px 0;width:100%;box-sizing:border-box}
button{background:#0d9488;color:#fff;border:0;border-radius:8px}a{color:#0d9488}
</style></head><body><header><b id="shop">SmartGrocer</b><span><a style="color:#fff" href="/subscribe">Plan</a> &middot;
<a style="color:#fff" href="/logout">Sign out</a></span></header><main>
<div id="lic" class="card muted"></div><div id="branches"></div>
<div class="card"><b>Top products (7 days, all branches)</b><table id="top"></table></div>
<div class="card"><b>Find stock in every branch</b><input id="q" placeholder="Item name or code" oninput="findStock()"><table id="stock"></table></div>
<div class="card"><b>Move stock between branches</b><select id="tf"></select><select id="tt"></select>
<input id="tc" placeholder="Item code"><input id="tq" type="number" placeholder="Quantity"><button onclick="transfer()">Request transfer</button>
<div id="tmsg" class="muted"></div><table id="tr"></table></div>
<p class="muted" id="upd"></p></main><script>
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
const lkr=c=>'LKR '+(c/100).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let csrf='';
async function load(){const r=await fetch('/api/owner/summary?days=7');if(r.status==401){location='/login';return}
const d=await r.json();csrf=d.csrf;document.getElementById('shop').textContent=d.shop;
document.getElementById('lic').innerHTML=esc(d.licence.message)+(d.licence.state!=='active'?' <a href="/subscribe">Renew</a>':'');
const days=[...Array(7).keys()].map(i=>{const t=new Date();t.setDate(t.getDate()-6+i);return t.toISOString().slice(0,10)});
let html='';let opts='';for(const b of d.branches){opts+=`<option value="${b.id}">${esc(b.name)}</option>`;
 const vals=days.map(x=>b.series[x]||0);const mx=Math.max(1,...vals);
 html+=`<div class="card"><b>${esc(b.name)}</b> <span class="muted">last sync ${esc((b.last_seen||'never').slice(0,16).replace('T',' '))}</span>
 <div class="big">${lkr(b.today_cents)}</div><div class="muted">today</div><table>${days.map((x,i)=>`<tr><td style="width:70px">${x.slice(5)}</td>
 <td><div class="bar" style="width:${Math.round(vals[i]/mx*100)}%"></div></td><td style="text-align:right">${lkr(vals[i])}</td></tr>`).join('')}</table>
 ${b.alerts.map(a=>`<div class="${a.level==='bad'?'bad':'warn'}">&#9888; ${esc(a.text)}</div>`).join('')}
 ${b.low_stock.length?`<div class="muted" style="margin-top:6px">Low stock: ${b.low_stock.map(s=>esc(s.name)+' ('+s.qty+')').join(', ')}</div>`:''}</div>`}
document.getElementById('branches').innerHTML=html||'<div class="card">No branches are sending data yet.</div>';
document.getElementById('tf').innerHTML='<option value="">From branch</option>'+opts;document.getElementById('tt').innerHTML='<option value="">To branch</option>'+opts;
document.getElementById('top').innerHTML=d.top_products.map(p=>`<tr><td>${esc(p.name)}</td><td>${p.units}</td><td style="text-align:right">${lkr(p.net_cents)}</td></tr>`).join('');
document.getElementById('tr').innerHTML=d.transfers.map(t=>`<tr><td>${esc(t.name||t.code)} x${t.qty}</td><td>${esc(t.from_name)} &rarr; ${esc(t.to_name)}</td><td>${t.status}</td></tr>`).join('');
document.getElementById('upd').textContent='Updated '+new Date().toLocaleTimeString()}
async function findStock(){const q=document.getElementById('q').value;if(q.length<2){document.getElementById('stock').innerHTML='';return}
const d=await (await fetch('/api/owner/stock?q='+encodeURIComponent(q))).json();
document.getElementById('stock').innerHTML=d.rows.map(r=>`<tr><td>${esc(r.name)}</td><td>${esc(r.branch)}</td><td style="text-align:right">${r.qty}</td></tr>`).join('')}
async function transfer(){const body={csrf,from_branch:tf.value,to_branch:tt.value,code:tc.value,qty:tq.value};
const r=await fetch('/api/owner/transfers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
const d=await r.json();document.getElementById('tmsg').textContent=d.ok?'Requested - the sending branch sees it at its next sync.':d.error;load()}
load();setInterval(load,60000);
</script></body></html>"""
