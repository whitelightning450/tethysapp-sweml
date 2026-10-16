const fs=require('fs'), vm=require('vm');
const src=fs.readFileSync(process.argv[2],'utf8');
function mkEl(){const e={children:[],style:{},id:'',innerHTML:'',innerText:'',appendChild(c){this.children.push(c);return c}};return e}
const legend=mkEl(), mapView=mkEl();
const doc={getElementById:id=>id==='legend'?legend:id==='map_view'?mapView:mkEl(),createElement:()=>mkEl()};
const ctx={$:()=>{},document:doc,console};
vm.createContext(ctx); vm.runInContext(src+';this.setFeatureColor=setFeatureColor;this.createLegend=createLegend;this.color_dict=color_dict;',ctx);
const f=v=>({get:()=>v});
let ok=true; const chk=(n,c)=>{console.log((c?'PASS':'FAIL'),n);ok&&=c};
const alpha=c=>parseFloat(c.match(/rgba\(.*,\s*([0-9.]+)\)/)[1]);
for (const v of [0,0.045,2.9,3,5.4,12,30,59.9,60,69.2,91.99]) { const c=ctx.setFeatureColor(f(v)); console.log('  SWE',v,'->',c); chk('defined color for '+v, typeof c==='string' && alpha(c)>0); }
ctx.createLegend(true);  const t2=legend.children[0].innerHTML, l2=legend.children[2].children.map(c=>c.innerText);
legend.children=[]; ctx.createLegend(false); const t1=legend.children[0].innerHTML, l1=legend.children[2].children.map(c=>c.innerText);
console.log('V2 legend:',t2,'|',l2.join(',')); console.log('V1 legend:',t1,'|',l1.join(','));
chk('V2 legend claims no unit', !/\bin\b/.test(l2.join(' ')) && /units to be confirmed/.test(t2));
chk('V1 legend keeps inches', l1.every(x=>x.endsWith(' in')) && t1==='Snow Water Equivalent (SWE)');
process.exit(ok?0:1);
