/* (31 Dec 2026) The web player's sound engine. Until now every piece of audio that arrived (about ten a second) was started as its own little
   player on its own timer, at its own speed. Safari starts such pieces on whole samples and resamples each one alone, so every seam can click:
   Matt heard "a continuous click" on radio.mattlock.ca while the player ran at speed 0.959 (player_stats.log, 24 Dec 16:15).
   This is ONE continuous reader over a buffer: no pieces, no seams. The speed follows the cushion so slowly that the pitch does not move, and running dry
   fades out and in instead of cutting. The same file is the page's side and the audio thread's side (AudioWorklet; ScriptProcessor on plain-http pages). */
(function(G){
function Core(outRate){this.o=outRate;this.N=24000*16;this.b=new Float32Array(this.N);this.reset();}
Core.prototype.reset=function(){this.w=0;this.p=0;this.on=false;this.g=0;this.gaps=0;this.started=false;this.sp=1;this.h=1;this.low=9;this.got=0;this.cut=0;};
Core.prototype.push=function(a){for(var i=0;i<a.length;i++)this.b[(this.w+i)%this.N]=a[i];this.w+=a.length;this.got+=a.length;
 if(this.w-this.p>24000*4&&!this.cut)this.cut=1;};                                    /* more than 4 s behind (the tab slept): fade, jump to 1 s, fade in */
Core.prototype.render=function(out){var n=out.length,N=this.N,b=this.b,T=24000,st=T/this.o,have=(this.w-this.p)/T,fs=1/(0.005*this.o);
 if(!this.on){if(have>=1||(this.started&&have>=0.8)){this.on=true;this.started=true;this.h=have;}else{for(var z=0;z<n;z++)out[z]=0;return;}}
 this.h+=(have-this.h)*Math.min(1,n/this.o/4);if(have<this.low)this.low=have;                /* the cushion, averaged over 4 s: lumps do not count */
 var want=1+Math.max(-0.05,Math.min(0.04,(this.h-1)*0.06));
 this.sp+=(want-this.sp)*Math.min(1,n/this.o/3);var d=st*this.sp;
 for(var i=0;i<n;i++){var left=this.w-this.p,down=this.cut||left<d*0.0075*this.o+4;
  if(down){this.g-=fs;if(this.g<=0){this.g=0;
    if(this.cut){this.p=Math.floor(this.w-T);this.cut=0;}
    else{for(;i<n;i++)out[i]=0;this.on=false;this.gaps++;this.low=0;return;}}}
  else if(this.g<1)this.g=Math.min(1,this.g+fs);
  var k=Math.floor(this.p),f=this.p-k,x0=k>0?b[(k-1)%N]:0,x1=b[k%N],x2=b[(k+1)%N],x3=b[(k+2)%N];
  out[i]=this.g*(x1+0.5*f*(x2-x0+f*(2*x0-5*x1+4*x2-x3+f*(3*(x1-x2)+x3-x0))));this.p+=d;}};
if(typeof registerProcessor==='function'){
 registerProcessor('sdr-pcm',class extends AudioWorkletProcessor{
  constructor(){super();this.c=new Core(sampleRate);this.k=0;this.port.onmessage=e=>{if(e.data==='reset')this.c.reset();else this.c.push(e.data);};}
  process(i,o){this.c.render(o[0][0]);if(++this.k%375===0)this.port.postMessage({gaps:this.c.gaps,sp:this.c.sp,low:this.c.low,have:(this.c.w-this.c.p)/24000});return true;}});
 return;}
var A={node:null,core:null,ctx:null,q:[],st:{gaps:0,sp:1,low:9,have:0},rep:0,t0:0,g0:0,n:0};
function make(ctx,dest){A.ctx=ctx;A.core=null;A.node=null;
 function old(){var c=A.core=new Core(ctx.sampleRate),s=ctx.createScriptProcessor(4096,1,1);s.onaudioprocess=function(e){c.render(e.outputBuffer.getChannelData(0));A.st={gaps:c.gaps,sp:c.sp,low:c.low,have:(c.w-c.p)/24000};};s.connect(dest);A.node=s;flush();}
 if(ctx.audioWorklet&&G.AudioWorkletNode)ctx.audioWorklet.addModule('/pcm_player.js').then(function(){var w=new AudioWorkletNode(ctx,'sdr-pcm',{numberOfInputs:0,numberOfOutputs:1,outputChannelCount:[1]});
   w.port.onmessage=function(e){A.st=e.data;};w.connect(dest);A.node=w;flush();}).catch(old);else old();}
function send(f){if(A.core)A.core.push(f);else A.node.port.postMessage(f);}
function flush(){var q=A.q;A.q=[];q.forEach(send);}
/* PCMOUT.push(audio context, where it goes, Int16Array at 24 kHz, kind of listen); PCMOUT.reset() at every new listen and at stop */
G.PCMOUT={push:function(ctx,dest,pcm,kind){if(A.ctx!==ctx)make(ctx,dest);var f=new Float32Array(pcm.length);for(var i=0;i<f.length;i++)f[i]=pcm[i]/32768;
  if(A.node)send(f);else A.q.push(f);
  var now=ctx.currentTime;A.n+=f.length/24000;if(!A.t0){A.t0=now;A.rep=now;A.g0=0;A.n=f.length/24000;}
  if(now-A.rep>=30){var s=A.st;try{fetch('/api/playerstat?kind='+encodeURIComponent(kind||'')+'&secs='+Math.round(now-A.t0)+'&holes='+(s.gaps-A.g0)+'&speed='+(+s.sp).toFixed(3)+'&low='+Math.min(9,s.low).toFixed(2)+'&est='+(A.n/(now-A.t0)).toFixed(3)).catch(function(){});}catch(e){}A.rep=now;A.g0=s.gaps;}},
 reset:function(){A.q=[];A.t0=0;A.st={gaps:0,sp:1,low:9,have:0};if(A.core)A.core.reset();else if(A.node)A.node.port.postMessage('reset');},stats:function(){return A.st;},Core:Core};
})(typeof globalThis!=='undefined'?globalThis:this);
