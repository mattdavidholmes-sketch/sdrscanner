/* (31 Dec 2026) FRS / GMRS tab: what is on the air on the 22 channels right now, who it is (channel + code), and a log of every transmission. */
(function(){
const ORDER={main:[15,1,16,2,17,3,18,4,19,5,20,6,21,7,22],low:[8,9,10,11,12,13,14]},ROWS=110;
let D=null,rev=-1,since=0,LOG=[],GR=[],TOTAL=0,busy=false,flt='',quiet=false,clip=null,clipB=null,act=false,editing='',lg=null;
const off={},root=document.getElementById('tab-walkie');
const q=s=>root.querySelector(s),mhz=n=>D.chans[n-1].mhz;
const ago=t=>{const s=D.now-t;return !t?'':s<50?'just now':s<3600?Math.max(1,Math.round(s/60))+' min ago':s<86400?Math.round(s/3600)+' h ago':Math.round(s/86400)+' d ago';};
const clock=t=>new Date(t*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit',second:'2-digit'});
const day=t=>{const d=new Date(t*1000),n=new Date(D.now*1000);const k=Math.round((new Date(n.toDateString())-new Date(d.toDateString()))/864e5);return k===0?'Today':k===1?'Yesterday':d.toLocaleDateString([],{weekday:'long',month:'long',day:'numeric'});};
const codeNo=t=>{const r=LOG.find(r=>r.tone===t&&r.code)||GR.find(g=>g.tone===t&&g.code);return r?r.code:null;};
const toneTxt=(t,c)=>!t?'no code':t==='?'?'code not read':(c?'code '+c+' \u00b7 ':'')+(t.startsWith('CTCSS')?(+t.slice(6)).toFixed(1)+' Hz':t);
const power=d=>d>=30?'strong':d>=15?'good':'weak';
root.innerHTML=`<style>
#tab-walkie .wtop{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px}#tab-walkie .wtop button,#tab-walkie select{min-height:44px;font:inherit}#tab-walkie .wtop button{font-weight:700}
#tab-walkie select,#tab-walkie input{background:var(--card2);color:var(--ink);border:1px solid var(--line);border-radius:10px;padding:0 10px;font:inherit}
#tab-walkie .wst{flex:1 1 240px;min-width:0}#tab-walkie .wf{display:grid;grid-template-columns:minmax(0,15fr) minmax(0,7fr);gap:14px;margin-top:12px}
#tab-walkie .wfb{min-width:0}#tab-walkie canvas{display:block;width:100%;height:190px;border-radius:0 0 8px 8px;background:#05070a;cursor:pointer}
#tab-walkie .wl{position:relative;height:30px}#tab-walkie .wl button{position:absolute;top:0;transform:translateX(-50%);width:24px;height:28px;padding:0;border:0;border-radius:7px 7px 0 0;background:transparent;color:var(--mute);font:600 .8rem var(--mono);cursor:pointer}
#tab-walkie .wl button.on{background:var(--acc);color:#04130a}#tab-walkie .wl button.solo{outline:2px solid var(--acc2);outline-offset:-2px}
#tab-walkie .wg{display:grid;grid-template-columns:repeat(auto-fill,minmax(168px,1fr));gap:8px;margin-top:12px}
#tab-walkie .wc{display:flex;align-items:center;gap:10px;padding:8px 10px;border:1px solid var(--line);border-radius:12px;background:var(--card);min-width:0}#tab-walkie .wc.on{border-color:var(--acc);background:color-mix(in srgb,var(--acc) 16%,var(--card))}#tab-walkie .wc.solo{border-color:var(--acc2)}
#tab-walkie .wc>div{min-width:0;flex:1}#tab-walkie .wc b{font-size:1.1rem}#tab-walkie .wc .sub{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}#tab-walkie .play{flex:none}
#tab-walkie .wcols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:14px;margin-top:14px;align-items:start}#tab-walkie h3{margin:0}
#tab-walkie .wr{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:4px 12px;align-items:center;padding:9px 0;border-top:1px solid var(--line)}#tab-walkie .wr .t{font-family:var(--mono);font-size:.85rem;white-space:nowrap}
#tab-walkie .wn{font-weight:600;overflow-wrap:anywhere}#tab-walkie .wd{padding:12px 0 6px;color:var(--mute);font-weight:600;font-size:.85rem}#tab-walkie .who{padding:12px 0;border-top:1px solid var(--line)}
#tab-walkie .who:first-child{border-top:0}#tab-walkie .wh{display:flex;align-items:end;gap:1px;height:22px;width:120px}#tab-walkie .wh i{flex:1;background:var(--acc2);min-height:1px;border-radius:1px}
#tab-walkie .lnk{background:none;border:0;padding:6px 2px;color:var(--acc2);font:inherit;cursor:pointer;min-height:36px}#tab-walkie .wr .play,#tab-walkie .who .play{width:36px;height:36px}
@media(max-width:1000px){#tab-walkie .wcols{grid-template-columns:minmax(0,1fr)}}
@media(max-width:760px){#tab-walkie .wf{grid-template-columns:minmax(0,1fr)}#tab-walkie canvas{height:130px}#tab-walkie .wl button{width:22px;font-size:.74rem}#tab-walkie .wg{grid-template-columns:repeat(2,minmax(0,1fr))}#tab-walkie .wc{padding:8px;gap:8px}}
</style>
<div class="card"><div class="wtop"><button id="wgo" class="ghost">Start</button><button id="wlisten" class="ghost">Listen</button>
<select id="wband" aria-label="which channels"><option value="both">All 22 channels</option><option value="main">1-7 and 15-22 only</option><option value="low">8-14 only</option></select>
<div class="wst"><div id="wline" style="font-weight:600">FRS / GMRS</div><div id="wsub" class="sub"></div></div></div>
<div class="wf"><div class="wfb" data-k="main"><div class="wl"></div><canvas width="256" height="${ROWS}"></canvas><div class="sub" style="margin-top:4px">462 MHz \u00b7 channels 1-7 and 15-22</div></div>
<div class="wfb" data-k="low"><div class="wl"></div><canvas width="256" height="${ROWS}"></canvas><div class="sub" style="margin-top:4px">467 MHz \u00b7 channels 8-14</div></div></div></div>
<div class="wg" id="wgrid"></div>
<div class="wcols"><div class="card"><h3>Who is on the air</h3><p class="sub" style="margin:4px 0 8px">Same channel and same code means the same group. Name the ones you recognize.</p><div id="wwho"></div>
<p class="sub" style="margin:14px 0 0">To talk, use a radio sold for FRS/GMRS. In Canada it needs no licence (2 W at most, no repeaters). Use the UV-32 to listen only on these channels. Code numbers are Motorola's; other brands can number codes above 38 differently, so go by the DCS number.</p></div>
<div class="card"><div style="display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin-bottom:6px"><h3 style="flex:1 1 120px">Activity log</h3><select id="wflt" aria-label="channel"></select><label class="sub" style="display:inline-flex;align-items:center;gap:6px;min-height:44px"><input type="checkbox" id="wq" style="width:18px;height:18px"> signals without voice</label><a class="lnk" href="/api/walkie.csv" download="frs_gmrs_log.csv" style="text-decoration:none">CSV</a></div><div id="wlog"></div></div></div>`;
for(const k in ORDER){const l=q('.wfb[data-k="'+k+'"] .wl');off[k]=document.createElement('canvas');off[k].width=256;off[k].height=ROWS;off[k].getContext('2d').fillRect(0,0,256,ROWS);
 l.innerHTML=ORDER[k].map(n=>`<button data-solo="${n}" title="listen to channel ${n}">${n}</button>`).join('');}
q('#wflt').innerHTML='<option value="">All channels</option>'+Array.from({length:22},(_,i)=>`<option value="${i+1}">Channel ${i+1}</option>`).join('');
const PAL=(()=>{const s=[[0,5,7,10],[20,8,18,34],[60,14,60,92],[110,40,160,120],[170,230,210,70],[255,255,120,70]],p=new Uint8Array(1024);for(let i=0;i<256;i++){let j=0;while(j<s.length-2&&i>s[j+1][0])j++;const a=s[j],b=s[j+1],f=(i-a[0])/(b[0]-a[0]);for(let c=0;c<3;c++)p[i*4+c]=a[c+1]+(b[c+1]-a[c+1])*f;p[i*4+3]=255;}return p;})();
function rows(k,rs){if(!rs.length)return;const c=off[k],g=c.getContext('2d'),n=Math.min(rs.length,ROWS);g.drawImage(c,0,0,256,ROWS-n,0,n,256,ROWS-n);const im=g.createImageData(256,n);
 rs.slice(-n).forEach((r,i)=>{const b=atob(r[1]),y=n-1-i;for(let x=0;x<256;x++){const v=b.charCodeAt(x)*4,o=(y*256+x)*4;im.data[o]=PAL[v];im.data[o+1]=PAL[v+1];im.data[o+2]=PAL[v+2];im.data[o+3]=255;}});g.putImageData(im,0,0);
 q('.wfb[data-k="'+k+'"] canvas').getContext('2d').drawImage(c,0,0);}
function set(el,h){if(el._h!==h){el._h=h;el.innerHTML=h;}}
function paint(){if(!D)return;const d=D,hear=d.mine,on=d.on;
 const b=q('#wgo');if(!act){b.textContent=on?'\u25a0 Stop':'\u25b6 Start';b.style.background=on?'#e5484d':'var(--acc)';b.style.color=on?'#fff':'#04130a';b.disabled=false;}
 const l=q('#wlisten');l.textContent=hear?'\u25a0 Stop listening':'\u25b6 Listen';l.classList.toggle('stopb',hear);if(!act)q('#wband').value=d.band;
 const talk=d.chans.filter(c=>c.on!==undefined&&(c.voice||c.db>12));
 q('#wline').textContent=d.dongle_lost?'Waiting for the dongle':hear?(d.solo?'Listening to channel '+d.solo+' only':'Listening to every channel')+', logging'+(d.solo?'':' too'):on?(d.running?'Watching since '+new Date(d.started*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}):d.listening?'Paused while you listen to something else':'Starting\u2026'):d.other?'The scan is on '+ovnWhat(d.other)+' right now':'Not watching';
 q('#wsub').textContent=talk.length?'On the air: '+talk.map(c=>'channel '+c.n+(c.now?' ('+toneTxt(c.now,codeNo(c.now))+')':'')).join(', '):d.running?'Quiet at the moment \u00b7 '+d.total_today+' transmissions in the last 24 h':on||hear?'':d.other?'Start switches it to FRS/GMRS.':'Start logs every transmission until you stop it, with no page open.';
 root.querySelectorAll('.wl button').forEach(x=>{const c=d.chans[x.dataset.solo-1];x.classList.toggle('on',c.on!==undefined&&(c.voice||c.db>12));x.classList.toggle('solo',hear&&d.solo===c.n);if(!x.style.left){const k=c.n>=8&&c.n<=14?'low':'main',s=d.spans[k];x.style.left=(c.mhz-s[0])/(s[1]-s[0])*100+'%';}});
 set(q('#wgrid'),d.chans.map(c=>{const o=c.on!==undefined&&(c.voice||c.db>12),so=hear&&d.solo===c.n;return `<div class="wc${o?' on':''}${so?' solo':''}"><button class="play${so?' stopb':''}" data-solo="${c.n}" title="${so?'stop':'listen to channel '+c.n}">${so?'\u25a0':'\u25b6'}</button><div><div><b>${c.n}</b> <span class="sub" style="font-family:var(--mono)">${c.mhz.toFixed(4)}</span></div><div class="sub">${o?'<span style="color:var(--acc)">talking'+(c.now?' \u00b7 '+toneTxt(c.now,codeNo(c.now)):'')+'</span>':c.last?ago(c.last)+(c.today?' \u00b7 '+c.today+'x':''):'not heard yet'}</div></div></div>`;}).join(''));}
function title(g){return g.name?esc(g.name):'Channel '+g.ch+', '+toneTxt(g.tone,g.code);}
function dialOn(g){if(g.tone==='?')return 'Channel '+g.ch+'. They talk too briefly for the code to be read yet.';return 'Set your radio to channel '+g.ch+', '+(!g.tone?'no code (0)':g.code?'code '+g.code+' ('+toneTxt(g.tone,0)+(g.inv?', or '+String(g.inv).padStart(3,'0')+' if it stays silent':'')+')':toneTxt(g.tone,0));}
function lists(){if(!D)return;
 if(!editing)set(q('#wwho'),GR.length?GR.map(g=>{const m=Math.max(...g.hours),best=g.hours.indexOf(m),h=x=>(x%12||12)+(x<12?' am':' pm');return `<div class="who"><div style="display:flex;gap:10px;align-items:start">${g.clip?`<button class="play" data-clip="${g.clip}" title="play the last one">\u25b6</button>`:''}<div style="flex:1;min-width:0"><div class="wn">${title(g)}</div><div class="sub">${dialOn(g)}</div><div class="sub">${g.n} transmission${g.n>1?'s':''} in ${g.talks} conversation${g.talks>1?'s':''}${g.days>1?' on '+g.days+' days':''} \u00b7 ${power(g.db)} signal \u00b7 ${ago(g.last)}</div></div><button class="lnk" data-edit="${esc(g.key)}">${g.name?'Rename':'Name'}</button></div>${g.n>4?`<div style="display:flex;align-items:end;gap:10px;margin-top:6px"><div class="wh" aria-hidden="true">${g.hours.map(x=>`<i style="height:${Math.round(x/m*100)}%"></i>`).join('')}</div><span class="sub">busiest around ${h(best)}</span></div>`:''}</div>`;}).join(''):'<div class="empty">Nobody heard yet. Groups show up here once someone talks.</div>');
 const L=LOG.filter(r=>(quiet||r.voice)&&(!flt||r.ch===+flt));let last='';
 set(q('#wlog'),L.length?L.slice(0,120).map(r=>{const d=day(r.t),hd=d!==last?`<div class="wd">${d}</div>`:'';last=d;const t=r.tone||r.like||(r.short?'?':'');return hd+`<div class="wr"><span class="t">${clock(r.t)}</span><div style="min-width:0"><div><b>Ch ${r.ch}</b> \u00b7 ${r.name?esc(r.name)+' \u00b7 ':''}${toneTxt(t,r.code||codeNo(t))}</div><div class="sub">${r.secs.toFixed(1)} s \u00b7 ${power(r.db)} (${r.db} dB)${r.voice?'':' \u00b7 no voice'}</div></div>${r.clip?`<button class="play" data-clip="${r.clip}" title="play this transmission">\u25b6</button>`:'<span></span>'}</div>`;}).join('')+(TOTAL>L.length&&!flt?`<div class="sub" style="padding-top:10px">${TOTAL} in the log. The CSV has all of them.</div>`:''):`<div class="empty">${D.on||D.mine?'Nothing heard yet. It lands here the moment someone talks.':'The log is empty. Press Start.'}</div>`);clipPaint();}
async function api(s){const r=await fetch('/api/walkie?rev='+rev+'&since='+since+(s||''),{cache:'no-store'});const d=await r.json();if(d.error)throw Error(d.error);d.total_today=d.chans.reduce((a,c)=>a+c.today,0);D=d;
 for(const k in d.spec){rows(k,d.spec[k]);d.spec[k].forEach(x=>{if(x[0]>since)since=x[0];});}if(d.log){LOG=d.log;GR=d.groups;TOTAL=d.total;rev=d.rev;}paint();const m=Math.floor(d.now/30);if(d.log||lg!==m){lg=m;lists();}}
async function tick(){if(tab!=='walkie'||document.hidden||busy)return;busy=true;try{await api();}catch(e){}busy=false;}
function clipPaint(){root.querySelectorAll('[data-clip]').forEach(b=>{const p=clip&&!clip.paused&&b.dataset.clip===clipB;b.textContent=p?'\u25a0':'\u25b6';b.classList.toggle('stopb',!!p);});}
function playClip(f){if(!clip){clip=new Audio();clip.onended=clip.onpause=clip.onplay=clipPaint;clip.onerror=()=>{toast('That clip is no longer kept');clipPaint();};}
 if(clipB===f&&!clip.paused){clip.pause();return;}clipB=f;clip.src='/api/walkie/clip?f='+encodeURIComponent(f);clip.play().catch(()=>{});clipPaint();}
function listen(n){const d=D;if(!d)return;if(d.mine&&(n===undefined||n===d.solo)){P.stop();MONCAT='';fetch('/api/walkie?solo=0');setTimeout(tick,600);return;}
 const go=()=>{if(!d.mine){QUICK=false;MONCAT='FRS GMRS';P.play(1,'monitor',n?'FRS/GMRS channel '+n:'FRS/GMRS: all channels');}setTimeout(tick,500);};fetch('/api/walkie?solo='+(n||0)).then(tick,tick);go();}
root.addEventListener('click',e=>{const s=e.target.closest('[data-solo]'),c=e.target.closest('[data-clip]'),ed=e.target.closest('[data-edit]');
 if(s){e.stopPropagation();listen(+s.dataset.solo);}else if(c){e.stopPropagation();playClip(c.dataset.clip);}
 else if(ed){const k=ed.dataset.edit,g=GR.find(x=>x.key===k),w=ed.closest('.who').querySelector('.wn');editing=k;w.innerHTML=`<form style="display:flex;gap:6px"><input maxlength="60" style="flex:1;min-width:0;min-height:40px" placeholder="Who is this?"><button class="ghost" style="min-height:40px">Save</button></form>`;const i=w.querySelector('input');i.value=g.name;i.focus();
  ed.style.visibility='hidden';w.querySelector('form').onsubmit=async v=>{v.preventDefault();editing='';q('#wwho')._h='';try{await api('&key='+encodeURIComponent(k)+'&name='+encodeURIComponent(i.value));}catch(x){toast('not saved');}lists();};i.onkeydown=v=>{if(v.key==='Escape'){editing='';q('#wwho')._h='';lists();}};}});
root.querySelectorAll('canvas').forEach(c=>c.onclick=e=>{if(!D)return;const k=c.parentNode.dataset.k,s=D.spans[k],r=c.getBoundingClientRect(),f=s[0]+(e.clientX-r.left)/r.width*(s[1]-s[0]);listen(ORDER[k].reduce((a,b)=>Math.abs(mhz(b)-f)<Math.abs(mhz(a)-f)?b:a));});
q('#wgo').onclick=async e=>{if(act||!D||!OVN)return;act=true;const on=!D.on;e.target.disabled=true;e.target.textContent=on?'Starting\u2026':'Stopping\u2026';if(on&&D.mine){try{OVN=await (await fetch('/api/overnight?on=1&cat=FRS%2FGMRS')).json();ovnPaint();}catch(x){}}else await scanGo(on,'FRS/GMRS',{});act=false;setTimeout(tick,200);};
q('#wlisten').onclick=()=>listen();q('#wband').onchange=async e=>{act=true;try{await api('&band='+e.target.value);}catch(x){}act=false;if(D.mine){toast('Applies the next time you press Listen');}};
q('#wflt').onchange=e=>{flt=e.target.value;lists();};q('#wq').onchange=e=>{quiet=e.target.checked;lists();};
setInterval(tick,700);window.walkieOpen=tick;
if(location.hash==='#walkie'){const b=document.querySelector('.tabs button[data-t="walkie"]');if(b)b.click();}
})();
