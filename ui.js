/* Ζωγραφίζει τις εφαρμογές της Νους. Παίρνει ένα δέντρο από στοιχεία και στέλνει πίσω ό,τι πατάει ο χρήστης. */
function NousUI(root,send){
 const HUE=["#338ced","#e76624","#00a888","#d28e05","#e24d8b","#0aac23","#9887ef"],keys=new Set(),mouse={x:0,y:0,down:false,n:0},pics=[],NS="http://www.w3.org/2000/svg";
 let taps=new Set(),snd=null,old=[],timers=[],busy=false,queue=[],alive=true;
 const E=(t,p={},...k)=>{const e=Object.assign(document.createElement(t),p);e.append(...k);return e};
 const S=(t,a={},...k)=>{const e=document.createElementNS(NS,t);for(const n in a)e.setAttribute(n,a[n]);e.append(...k);return e};
 const num=v=>typeof v==="number"?v.toLocaleString("el-GR",{maximumFractionDigits:3}):v==null?"":String(v);
 // ένα γεγονός τη φορά. Τα ρολόγια δεν μαζεύονται στην ουρά, οι αλλαγές ίδιου πεδίου κρατάνε την τελευταία
 function emit(id,v,tick){if(!alive)return;if(tick&&(busy||queue.length))return again(id);const e={t:"event",id,v};if(!tick)queue=queue.filter(q=>!(q.id===id&&id.startsWith("in:")));queue.push(e);pump()}
 function pump(){if(busy||!queue.length)return;busy=true;const e=queue.shift();root.classList.toggle("wait",true);send({...e,keys:[...keys],taps:[...taps],mouse:{...mouse}});taps=new Set()}
 let due=new Map();
 const again=id=>{const s=due.get(id);if(s)timers.push(setTimeout(()=>emit(id,null,true),s*1000))};
 const onKey=e=>{const typing=/INPUT|TEXTAREA|SELECT/.test(e.target.tagName);if(e.type==="keydown"&&!typing){if(due.size&&(e.key.startsWith("Arrow")||e.key===" "))e.preventDefault();keys.add(e.key);taps.add(e.key)}else keys.delete(e.key)};
 const clear=()=>keys.clear();
 addEventListener("keydown",onKey);addEventListener("keyup",onKey);addEventListener("blur",clear);
 function paint(c,n){
  const r=Math.min(2,devicePixelRatio||1);if(c.width!==n.w*r||c.height!==n.h*r){c.width=n.w*r;c.height=n.h*r;c.style.aspectRatio=n.w+"/"+n.h;c.style.width=n.w+"px"}
  const g=c.getContext("2d");g.setTransform(r,0,0,r,0,0);g.clearRect(0,0,n.w,n.h);if(n.color){g.fillStyle=n.color;g.fillRect(0,0,n.w,n.h)}
  for(const o of n.c){const a=o.a||[];g.fillStyle=g.strokeStyle=o.color||"#8f82ff";
   if(o.k==="rect")g.fillRect(...a);else if(o.k==="circle"){g.beginPath();g.arc(a[0],a[1],Math.max(0,a[2]),0,7);g.fill()}
   else if(o.k==="line"){g.lineWidth=o.w;g.beginPath();g.moveTo(a[0],a[1]);g.lineTo(a[2],a[3]);g.stroke()}
   else if(o.k==="write"){g.font=`600 ${o.size}px Inter,"Segoe UI",sans-serif`;g.textAlign=o.mid?"center":"left";g.textBaseline=o.mid?"middle":"alphabetic";g.fillText(o.v,a[0],a[1])}
   else if(o.k==="pic"){const p=pics[o.i];if(p&&p.complete&&p.naturalWidth){g.imageSmoothingEnabled=p.naturalWidth>64;g.drawImage(p,...a)}}}}
 function chart(n){
  let d=n.v||[];const box=E("div",{className:"cl"});if(n.title)box.append(E("b",{},n.title));
  if(n.kind==="pie"||n.kind==="bar"){
   const p=(Array.isArray(d)?d.map((v,i)=>Array.isArray(v)?v:[String(i+1),v]):Object.entries(d)).filter(x=>x[1]>=0),one=n.kind==="bar",sum=p.reduce((s,x)=>s+x[1],0)||1,max=Math.max(...p.map(x=>x[1]),1e-9);
   if(one)p.forEach(([k,v])=>box.append(E("div",{},E("div",{style:"display:flex;justify-content:space-between"},E("span",{},String(k)),E("b",{},num(v))),E("div",{className:"pg"},E("i",{style:"width:"+100*v/max+"%;background:"+HUE[0]})))));
   else{const s=S("svg",{viewBox:"-101 -101 202 202",width:220,height:220});let a=-Math.PI/2;p.forEach(([,v],i)=>{const b=a+2*Math.PI*Math.min(v/sum,.99999);s.append(S("path",{d:`M0 0L${100*Math.cos(a)} ${100*Math.sin(a)}A100 100 0 ${b-a>Math.PI?1:0} 1 ${100*Math.cos(b)} ${100*Math.sin(b)}Z`,fill:HUE[i]||"#8a8b9c",stroke:"#17181f","stroke-width":2}));a=b});
    box.append(s,E("div",{className:"lgd"},...p.map(([k,v],i)=>E("span",{},E("i",{style:"background:"+(HUE[i]||"#8a8b9c")}),k+" "+Math.round(100*v/sum)+"%"))))}
   return box}
  const many=!Array.isArray(d)?Object.entries(d):[["",d]],W=560,H=220,vals=many.flatMap(x=>x[1]).filter(v=>typeof v==="number");if(!vals.length){box.append(E("p",{},"Δεν υπάρχουν αριθμοί ακόμα."));return box}
  let lo=Math.min(...vals),hi=Math.max(...vals);if(lo>0&&lo<hi*.6)lo=0;if(lo===hi){lo-=1;hi+=1}const y=v=>H-22-(H-34)*(v-lo)/(hi-lo),s=S("svg",{viewBox:`0 0 ${W} ${H}`,width:W,role:"img"});
  [lo,(lo+hi)/2,hi].forEach(v=>{const t=S("text",{x:52,y:y(v)+4,"text-anchor":"end"});t.textContent=num(+v.toPrecision(3));s.append(S("line",{x1:60,x2:W,y1:y(v),y2:y(v),stroke:"#2b2c38"}),t)});
  many.forEach(([,l],i)=>{const st=Math.max(1,Math.ceil(l.length/500)),q=l.map((v,j)=>[j,v]).filter(([j,v])=>typeof v==="number"&&(j%st===0||j===l.length-1));s.append(S("polyline",{points:q.map(([j,v])=>(62+(W-68)*(l.length>1?j/(l.length-1):.5)).toFixed(1)+","+y(v).toFixed(1)).join(" "),fill:"none",stroke:HUE[i]||"#8a8b9c","stroke-width":2.5,"stroke-linejoin":"round"}))});
  box.append(s);if(many.length>1)box.append(E("div",{className:"lgd"},...many.map(([k],i)=>E("span",{},E("i",{style:"background:"+(HUE[i]||"#8a8b9c")}),k))));return box}
 function make(n){
  const id=n.id;let e,i;
  switch(n.k){
  case"title":return E("h1",{},n.v);
  case"text":e=E("p",{},n.v);if(n.color)e.style.color=n.color;if(n.size)e.style.fontSize=n.size+"px";return e;
  case"button":e=E("button",{type:"button",onclick:()=>{emit(id)}},n.v);if(n.color)e.style.background=n.color;return e;
  case"field":case"area":i=E(n.k==="area"?"textarea":"input",{value:n.v,id:"n-"+id});if(n.number){i.type="number";i.step="any"}i.oninput=()=>{clearTimeout(i.t);i.t=setTimeout(()=>emit(id,n.number?(i.value===""?0:+i.value):i.value),180)};i.onchange=()=>{clearTimeout(i.t);emit(id,n.number?+i.value:i.value)};return E("label",{},n.label,i);
  case"slider":{const o=E("b",{style:"color:var(--ink)"},num(n.v));i=E("input",{type:"range",min:n.min,max:n.max,step:n.step,id:"n-"+id});i.value=n.v;i.oninput=()=>{o.textContent=num(+i.value);emit(id,+i.value)};return E("label",{},E("span",{},n.label+": ",o),i)}
  case"check":i=E("input",{type:"checkbox",checked:!!n.v,id:"n-"+id,onchange:()=>emit(id,i.checked)});return E("label",{className:"ck"},i,n.label);
  case"choice":i=E("select",{id:"n-"+id,onchange:()=>emit(id,n.options[i.selectedIndex])},...n.options.map(o=>E("option",{selected:o===n.v},String(o))));return E("label",{},n.label,i);
  case"row":case"column":e=E("div",{className:n.k==="row"?"rw":"cl"});sync(e,n.c,[]);return e;
  case"card":e=E("div",{className:"cd"});if(n.v)e.append(E("b",{},n.v));{const b=E("div",{className:"cl"});sync(b,n.c,[]);e.append(b)}return e;
  case"canvas":e=E("canvas");{const at=ev=>{const r=e.getBoundingClientRect();mouse.x=(ev.clientX-r.left)*n.w/r.width;mouse.y=(ev.clientY-r.top)*n.h/r.height};e.onpointermove=at;e.onpointerdown=ev=>{at(ev);mouse.down=true;mouse.n++;if(!due.size)emit("canvas")};onpointerup=()=>{mouse.down=false}}paint(e,n);return e;
  case"chart":return chart(n);
  case"table":return E("div",{className:"tb"},E("table",{},...(n.head?[E("tr",{},...n.head.map(h=>E("th",{},String(h))))]:[]),...n.v.map(r=>E("tr",{},...r.map(c=>E("td",{},num(c)))))));
  case"progress":return E("div",{className:"pg"},E("i",{style:"width:"+100*n.v+"%"}));
  case"image":{const h=n.v.length,w=h?n.v[0].length:0;e=E("canvas",{width:w||1,height:h||1});e.style.cssText=`width:${n.size}px;image-rendering:pixelated`;if(w){const g=e.getContext("2d"),m=g.createImageData(w,h),f=n.v.flat(2),k=Math.max(...f)<=1?255:1;n.v.flat().forEach((p,j)=>{const c=Array.isArray(p)?p:[p,p,p];m.data.set([c[0]*k,c[1]*k,c[2]*k,255],j*4)});g.putImageData(m,0,0)}return e}
  case"chat":{const l=E("div",{className:"cht"},...n.v.map(([w,t])=>E("div",{className:w},t)));i=E("input",{placeholder:"Γράψε μήνυμα",ariaLabel:"Μήνυμα",id:"n-"+id});const f=E("form",{onsubmit:ev=>{ev.preventDefault();const t=i.value.trim();if(!t)return;i.value="";l.append(E("div",{className:"me"},t),E("div",{},"Σκέφτεται…"));emit(id,t)}},i,E("button",{},"Στείλε"));return E("div",{className:"cl"},l,f)}
  case"every":return E("span",{hidden:true})}
  return E("p",{},JSON.stringify(n))}
 // κρατάει ό,τι δεν άλλαξε, ώστε να μη χάνεται ο δρομέας και το παιχνίδι να μην τρεμοπαίζει
 function sync(box,tree,was){
  tree.forEach((n,i)=>{const o=was[i],d=box.childNodes[i];
   if(o&&d&&JSON.stringify(o)===JSON.stringify(n))return;
   if(o&&d&&o.k===n.k){
    if(n.k==="canvas"&&o.w===n.w&&o.h===n.h)return paint(d,n);
    if(n.k==="row"||n.k==="column")return sync(d,n.c,o.c);
    if(n.k==="card"&&o.v===n.v)return sync(d.lastChild,n.c,o.c);
    if(o.id===n.id&&/^(field|area|slider)$/.test(n.k)&&o.label===n.label&&o.min===n.min&&o.max===n.max&&!!o.number===!!n.number){const inp=d.querySelector("input,textarea");if(document.activeElement!==inp||(n.v===""&&o.v!=="")){inp.value=n.v}if(n.k==="slider"&&document.activeElement!==inp)d.querySelector("b").textContent=num(n.v);return}}
   const f=document.activeElement&&d&&d.contains(document.activeElement)?document.activeElement.id:"",e=make(n);if(d)d.replaceWith(e);else box.append(e);if(f)document.getElementById(f)?.focus()});
  while(box.childNodes.length>tree.length)box.lastChild.remove()}
  const TUNE={"πόντος":[[660,.07],[990,.12]],"άλμα":[[300,.05],[520,.1]],"χτύπημα":[[180,.09],[90,.14]],"νίκη":[[523,.1],[659,.1],[784,.1],[1047,.22]],"τέλος":[[392,.16],[330,.16],[262,.3]]};
 function beep(name){try{snd=snd||new AudioContext();let t=snd.currentTime;for(const[f,d]of TUNE[name]||TUNE["πόντος"]){const o=snd.createOscillator(),g=snd.createGain();o.type="square";o.frequency.value=f;g.gain.setValueAtTime(.05,t);g.gain.exponentialRampToValueAtTime(.001,t+d);o.connect(g).connect(snd.destination);o.start(t);o.stop(t+d);t+=d}}catch{}}
 return{extra(m){if(m.t==="asset"){const i=new Image();if(/^data:image\//.test(m.src))i.src=m.src;pics[m.i]=i}else if(m.t==="sound")beep(m.name)},show(m){busy=false;root.className="nu";timers.forEach(clearTimeout);timers=[];due=new Map();sync(root,m.tree,old);old=m.tree;const walk=l=>l.forEach(n=>{if(n.k==="every"){due.set(n.id,n.s);again(n.id)}if(n.c&&n.k!=="canvas")walk(n.c)});walk(m.tree);pump()},
  fail(){busy=false;pump()},send:e=>send(e),
  close(){alive=false;if(snd)snd.close();timers.forEach(clearTimeout);removeEventListener("keydown",onKey);removeEventListener("keyup",onKey);removeEventListener("blur",clear);root.textContent="";old=[]}}}
