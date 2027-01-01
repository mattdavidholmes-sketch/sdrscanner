/* (31 Dec 2026) Snow tab: which of the networks a plow or salter could be on is reaching this antenna, and which voice channels are keyed right now.
   One pass = five tunings of a few seconds (power only). Passes in snow and passes without are kept apart, so the channels that get busy WHEN IT SNOWS stand out. */
(function(){
const root=document.getElementById('tab-snow');if(!root)return;
let D=null,act=false,open={};
const q=s=>root.querySelector(s),E=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pct=v=>v==null?'-':v>=0.995?'100%':v<0.005?'0%':Math.round(v*100)+'%';
const ago=t=>{const s=D.now-t;return s<90?'just now':s<3600?Math.round(s/60)+' min ago':s<86400?Math.round(s/3600)+' h ago':Math.round(s/86400)+' d ago';};
const COL={works:'#f5c542',city:'#4cc9f0',city2:'#4895ef',fleet:'#80ed99',onq:'#ff8fab',miller:'#c8b6ff'};
root.innerHTML=`<style>
#tab-snow .stop{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px}#tab-snow .stop button{min-height:44px;font:inherit;font-weight:700}
#tab-snow .sst{flex:1 1 240px;min-width:0}#tab-snow .sw{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px;margin-top:12px}
#tab-snow canvas{display:block;width:100%;height:120px;border-radius:8px 8px 0 0;background:#05070a;image-rendering:pixelated}
#tab-snow .mk{position:relative;height:10px;background:#0b0f14;border-radius:0 0 8px 8px}#tab-snow .mk i{position:absolute;top:0;width:3px;height:10px;margin-left:-1px;border-radius:1px}
#tab-snow .sys{border:1px solid var(--line);border-radius:12px;background:var(--card);padding:12px 14px;margin-top:10px}#tab-snow .sys.hot{border-color:var(--acc)}
#tab-snow .sh{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center}#tab-snow .sh b{font-size:1.02rem}#tab-snow .sh .dot{width:10px;height:10px;border-radius:50%;flex:none}
#tab-snow .sh .grow{flex:1 1 200px;min-width:0}#tab-snow .tg{font:600 .78rem var(--mono);padding:3px 8px;border-radius:999px;border:1px solid var(--line);white-space:nowrap}
#tab-snow .tg.y{border-color:var(--acc);color:var(--acc)}#tab-snow .tg.n{opacity:.7}#tab-snow .tg.hot{background:var(--acc);color:#04130a;border-color:var(--acc)}
#tab-snow .lnk{background:none;border:0;padding:6px 2px;color:var(--acc2);font:inherit;cursor:pointer;min-height:36px}
#tab-snow table{width:100%;border-collapse:collapse;margin-top:8px;font-size:.86rem}#tab-snow td,#tab-snow th{padding:5px 8px 5px 0;text-align:left;border-top:1px solid var(--line);white-space:nowrap}
#tab-snow th{color:var(--mute);font-weight:600;border-top:0}#tab-snow td.f{font-family:var(--mono)}#tab-snow .bar{display:inline-block;width:70px;height:8px;border-radius:4px;background:var(--card2);vertical-align:middle;overflow:hidden;margin-right:6px}
#tab-snow .bar i{display:block;height:100%;background:var(--acc)}#tab-snow .tw{overflow-x:auto}
</style>
<div class="card"><div class="stop"><button id="sgo" class="ghost">Run the check</button>
<label class="sub" style="display:inline-flex;align-items:center;gap:8px;min-height:44px"><input type="checkbox" id="sauto" style="width:18px;height:18px"> by itself when it snows (one look every 20 min)</label>
<div class="sst"><div id="sline" style="font-weight:600">Snow check</div><div id="ssub" class="sub"></div></div></div>
<div class="sw" id="swf"></div>
<p class="sub" style="margin:10px 0 0">One look takes under a minute and borrows the receiver: it will not start while you are listening or SDRTrunk is running. It measures power only. A voice channel that is keyed could be a plow or a taxi - press Decode on the busy network and SDRTrunk's call list says who it is.</p></div>
<div id="ssys"></div>`;
function draw(){
 const box=q('#swf'),ks=Object.keys(D.spec||{}).sort((a,b)=>a-b);
 if(box.dataset.k!==ks.join()+'|'+(D.last?D.last.t:0)){box.dataset.k=ks.join()+'|'+(D.last?D.last.t:0);
  box.innerHTML=ks.map(k=>{const s=D.spec[k];return `<div><canvas width="256" height="${Math.max(1,s.rows.length)}" data-k="${k}"></canvas><div class="mk">${s.marks.map(m=>`<i title="${(+m[2]).toFixed(4)} MHz" style="left:${((m[2]-s.span[0])/(s.span[1]-s.span[0])*100).toFixed(2)}%;background:${COL[m[0]]||'#888'};opacity:${m[1]==='cc'?1:.55}"></i>`).join('')}</div><div class="sub" style="margin-top:4px">${s.span[0].toFixed(3)} - ${s.span[1].toFixed(3)} MHz</div></div>`;}).join('')||'<div class="sub">No look yet. Press Run the check.</div>';
  ks.forEach(k=>{const c=box.querySelector('canvas[data-k="'+k+'"]'),rows=D.spec[k].rows;if(!c||!rows.length)return;const x=c.getContext('2d'),im=x.createImageData(256,rows.length);
   rows.forEach((r,y)=>{const b=atob(r);for(let i=0;i<256;i++){const v=b.charCodeAt(i),o=(y*256+i)*4;im.data[o]=Math.min(255,Math.max(0,(v-90)*2.2));im.data[o+1]=Math.min(255,v*1.25);im.data[o+2]=Math.min(255,40+v*.5);im.data[o+3]=255;}});x.putImageData(im,0,0);});}
 const hot=Math.max(0,...D.systems.map(s=>s.talk_secs||0));
 q('#ssys').innerHTML=D.systems.map(s=>{const isHot=s.talk>0&&s.talk_secs===hot;
  const reach=!s.looked?'<span class="tg n">not looked at yet</span>':s.reach===true?`<span class="tg y">control channel heard \u00b7 ${Math.round(s.cc_db)} dB</span>`:s.reach===false?'<span class="tg n">control channel NOT heard here</span>':'<span class="tg n">no control channel</span>';
  const talk=!s.looked?'':s.talk?`<span class="tg ${isHot?'hot':'y'}">${s.talk} voice channel${s.talk>1?'s':''} keyed \u00b7 ${s.talk_secs} s</span>`:'<span class="tg n">no voice channel keyed</span>';
  const cmp=(s.snow_duty!=null||s.dry_duty!=null)?`<span class="tg n" title="share of the time its voice channels were keyed, all looks so far">in snow ${pct(s.snow_duty)} \u00b7 without ${pct(s.dry_duty)}</span>`:'';
  const rows=open[s.key]?`<div class="tw"><table><tr><th>MHz</th><th></th><th>keyed now</th><th>times</th><th>strength</th><th>in snow</th><th>without</th></tr>${s.chans.map(c=>`<tr><td class="f">${c.mhz.toFixed(4)}</td><td>${c.role==='cc'?'control':'voice'}</td><td><span class="bar"><i style="width:${Math.round((c.duty||0)*100)}%"></i></span>${pct(c.duty)}</td><td>${c.n==null?'-':c.n}</td><td>${c.db==null?'-':(c.duty>0?Math.round(c.db)+' dB':'-')}</td><td>${pct(c.snow)}</td><td>${pct(c.dry)}</td></tr>`).join('')}</table></div>`:'';
  return `<div class="sys${isHot?' hot':''}"><div class="sh"><span class="dot" style="background:${COL[s.key]||'#888'}"></span><div class="grow"><b>${E(s.name)}</b><div class="sub">${E(s.mode)}</div></div>${reach}${talk}${cmp}
  ${s.target?`<button class="ghost" data-dec="${E(s.target)}" data-n="${E(s.name)}" data-m="${s.chans[0].mhz}" style="min-height:40px">Decode in SDRTrunk</button>`:''}</div>
  <p class="sub" style="margin:8px 0 0">${E(s.why)}</p><button class="lnk" data-open="${s.key}">${open[s.key]?'Hide the channels':'Show the channels ('+s.chans.length+')'}</button>${rows}</div>`;}).join('');
 const b=q('#sgo');b.disabled=!!D.busy;b.textContent=D.busy?'Looking\u2026':'Run the check';q('#sauto').checked=!!D.auto;
 q('#sline').textContent=D.busy?('Looking: '+(D.step||'starting')):D.err?D.err:D.last?('Last look '+ago(D.last.t)+(D.last.snow?' \u00b7 it was snowing':' \u00b7 no snow')+(D.last.wx&&D.last.wx.temp!=null?' \u00b7 '+Math.round(D.last.wx.temp)+'\u00b0C':'')):'No look yet';
 q('#ssub').textContent=(D.n_snow+D.n_dry)?(D.n_snow+' look'+(D.n_snow===1?'':'s')+' in snow, '+D.n_dry+' without, kept for comparison'):'Run it once now for the dry baseline, then again when it snows.';
}
async function tick(force){if(act||(!force&&root.offsetParent===null))return;act=true;try{D=await (await fetch('/api/snow')).json();draw();}catch(e){}act=false;}
q('#sgo').onclick=async()=>{try{D=await (await fetch('/api/snow?run=1')).json();draw();}catch(e){}};
q('#sauto').onchange=async e=>{try{D=await (await fetch('/api/snow?auto='+(e.target.checked?1:0))).json();draw();}catch(x){}};
root.addEventListener('click',e=>{const o=e.target.closest('[data-open]');if(o){open[o.dataset.open]=!open[o.dataset.open];draw();return;}
 const d=e.target.closest('[data-dec]');if(d&&typeof P!=='undefined'&&P.sdrt){P.sdrt(d.dataset.dec,d.dataset.n,d.dataset.m);}});
setInterval(()=>tick(false),2500);window.snowOpen=()=>tick(true);
if(location.hash==='#snow'){const b=document.querySelector('.tabs button[data-t="snow"]');if(b)b.click();}
})();
