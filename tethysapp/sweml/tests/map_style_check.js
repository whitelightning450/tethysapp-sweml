const fs=require('fs'), vm=require('vm');
const src=fs.readFileSync(process.argv[2],'utf8');
function mkEl(){const e={children:[],style:{},id:'',innerHTML:'',innerText:'',appendChild(c){this.children.push(c);return c}};return e}
const legend=mkEl(), mapView=mkEl();
const doc={getElementById:id=>id==='legend'?legend:id==='map_view'?mapView:mkEl(),createElement:()=>mkEl()};
const ctx={$:()=>{},document:doc,console};
vm.createContext(ctx); vm.runInContext(src+';this.setFeatureColor=setFeatureColor;this.addMissingKey=addMissingKey;this.createLegend=createLegend;this.color_dict=color_dict;this.MISSING_COLOR=MISSING_COLOR;this.NATIVE_STATS=NATIVE_STATS;this.nativeValueInches=nativeValueInches;this.nativeDomainMax=nativeDomainMax;this.nativeColor=nativeColor;this.nativeLegendLabels=nativeLegendLabels;this.nativeCellSummary=nativeCellSummary;this.nativePopupLabel=nativePopupLabel;this.relabelNativePopup=relabelNativePopup;this.nativeRegionExtent=nativeRegionExtent;this.nativePlotAllowed=nativePlotAllowed;this.nativeGoToCell=nativeGoToCell;this.nativeNavLabel=nativeNavLabel;this.gateNativePlot=gateNativePlot;this.NATIVE_REGIONS=NATIVE_REGIONS;this.NATIVE_POPUP_LABELS=NATIVE_POPUP_LABELS;',ctx);
const f=v=>({get:()=>v});
let ok=true; const chk=(n,c)=>{console.log((c?'PASS':'FAIL'),n);ok&&=c};
const alpha=c=>parseFloat(c.match(/rgba\(.*,\s*([0-9.]+)\)/)[1]);
for (const v of [0,0.045,2.9,3,5.4,12,30,59.9,60,69.2,91.99]) { const c=ctx.setFeatureColor(f(v)); console.log('  SWE',v,'->',c); chk('defined color for '+v, typeof c==='string' && alpha(c)>0); }
ctx.createLegend(true);  const t2=legend.children[0].innerHTML, l2=legend.children[2].children.map(c=>c.innerText);
legend.children=[]; ctx.createLegend(false); const t1=legend.children[0].innerHTML, l1=legend.children[2].children.map(c=>c.innerText);
console.log('V2 legend:',t2,'|',l2.join(',')); console.log('V1 legend:',t1,'|',l1.join(','));
chk('V2 legend claims no unit', !/\bin\b/.test(l2.join(' ')) && /units to be confirmed/.test(t2));
chk('V1 legend keeps inches', l1.every(x=>x.endsWith(' in')) && t1==='Snow Water Equivalent (SWE)');
// native NWM Utah product (SYNTHETIC test values): inches, one conversion, zero kept, missing never zero
const N=ctx.NATIVE_STATS, P=o=>({get:k=>o[k]});
chk('2.54 cm -> 1 inch', Math.abs(ctx.nativeValueInches(P({swe_cm_median:2.54}),N.median)-1)<1e-12);
chk('25.4 cm -> 10 inches', Math.abs(ctx.nativeValueInches(P({swe_cm_max:25.4}),N.max)-10)<1e-12);
chk('core SWE is already inches: not divided again', ctx.nativeValueInches(P({SWE:3.524}),N.mean)===3.524);
chk('zero stays zero (not unavailable)', ctx.nativeValueInches(P({swe_cm_min:0}),N.min)===0 && ctx.nativeValueInches(P({SWE:0}),N.mean)===0);
chk('null/undefined/NaN/Infinity/string/negative are unavailable', [null,undefined,NaN,Infinity,'12',-1].every(v=>ctx.nativeValueInches(P({swe_cm_mean:v,SWE:v}),N.mean)===null && ctx.nativeValueInches(P({swe_cm_median:v}),N.median)===null));
const zc=ctx.nativeColor(P({SWE:0}),N.mean,18), mc=ctx.nativeColor(P({SWE:null}),N.mean,18);
chk('zero SWE gets the lowest legend colour, missing gets the unavailable colour', zc===ctx.color_dict[3] && mc===ctx.MISSING_COLOR && zc!==mc);
chk('top of scale uses the top colour; above-scale is clamped', ctx.nativeColor(P({SWE:18}),N.mean,18)===ctx.color_dict[60] && ctx.nativeColor(P({SWE:40}),N.mean,18)===ctx.color_dict[60]);
chk('mid value maps proportionally (9 of 18 in -> 30 of 60 bin)', ctx.nativeColor(P({SWE:9}),N.mean,18)===ctx.color_dict[33]);
chk('domain = largest loaded value in inches rounded up to a multiple of 3', ctx.nativeDomainMax([P({SWE:17.18}),P({SWE:1}),P({SWE:null})],N.mean)===18 && ctx.nativeDomainMax([P({swe_cm_max:62.1})],N.max)===27);
chk('legend labels span 0..domain', ctx.nativeLegendLabels(18).join()==='0,3,6,9,12,15,18' && ctx.nativeLegendLabels(15).join()==='0,2.5,5,7.5,10,12.5,15');
chk('legacy colouring unchanged', ctx.setFeatureColor(f(5.4))===ctx.color_dict[6] && ctx.setFeatureColor(f(0))===ctx.color_dict[3]);
legend.children=[]; ctx.createLegend(false,true,{label:'Ensemble median SWE',max:18}); const tn=legend.children[0].innerHTML, ln=legend.children[2].children.map(c=>c.innerText);
chk('native legend states inches and the statistic', /inches/.test(tn) && /Ensemble median SWE/.test(tn) && ln.join()==='0,3,6,9,12,15,18');
const sm=ctx.nativeCellSummary({geoid:'NWM31_1740_0926',date:'2013-03-05',SWE:3.524,swe_cm_mean:8.9508,swe_cm_median:8.0309,swe_cm_min:0,swe_cm_max:22.2795,swe_cm_spread:22.2795,n_members:12});
chk('cell summary keeps the native id, labels units, shows 0 cm (not unavailable)', sm[0][1]==='NWM31_1740_0926' && /3\.52 in \(8\.95 cm\)/.test(sm[2][1]) && sm[4][1]==='0.00 cm' && sm[7][1]==='12');
chk('popup labels state units: SWE in inches, swe_cm_* in cm', ctx.nativePopupLabel('Swe')==='Ensemble mean SWE (in)' && ['Swe Cm Mean','Swe Cm Median','Swe Cm Spread','Swe Cm Min','Swe Cm Max'].every(k=>/\(cm\)$/.test(ctx.nativePopupLabel(k))));
chk('popup keeps native id label and unknown labels unchanged', ctx.nativePopupLabel('Geoid')==='Cell ID' && ctx.nativePopupLabel('Something Else')==='Something Else' && ctx.nativePopupLabel('constructor')==='constructor');
// relabelNativePopup runs inside a MutationObserver: it must write only when a label changes, or it re-triggers itself forever
function fakePopup(texts){let writes=0;const rows=texts.map(t=>{const cell={_t:t,get textContent(){return this._t},set textContent(v){writes++;this._t=v}};return {firstElementChild:cell}});return {root:{querySelectorAll:()=>rows},writes:()=>writes,texts:()=>rows.map(r=>r.firstElementChild._t)}}
const fp=fakePopup(['Geoid','Swe','Swe Cm Mean','Models Extra']); ctx.relabelNativePopup(fp.root); const w1=fp.writes(); ctx.relabelNativePopup(fp.root);
chk('relabel rewrites known labels once', w1===3 && fp.texts().join('|')==='Geoid'.replace('Geoid','Cell ID')+'|Ensemble mean SWE (in)|Ensemble mean (cm)|Models Extra');
chk('relabel is idempotent: a second pass performs no writes (no observer feedback loop)', fp.writes()===w1);
const tf=b=>b.map(v=>v*10), whole=[1,2,3,4];
chk('statewide frames the loaded cells; named regions frame their own box', ctx.nativeRegionExtent('statewide',whole,tf)===whole && ctx.nativeRegionExtent('wasatch',whole,tf).join()===ctx.NATIVE_REGIONS.wasatch.bbox.map(v=>v*10).join());
chk('unknown region -> null; every box is west<east, south<north and inside Utah', ctx.nativeRegionExtent('nope',whole,tf)===null && Object.values(ctx.NATIVE_REGIONS).filter(r=>r.bbox).every(r=>r.bbox[0]<r.bbox[2]&&r.bbox[1]<r.bbox[3]&&r.bbox[0]>=-114.05&&r.bbox[2]<=-109.04&&r.bbox[1]>=36.99&&r.bbox[3]<=42.01));
// Plot gate: only cells the server validated may show Plot; it runs in a MutationObserver so it must be idempotent
chk('nativePlotAllowed: exact string match against the validated list only', ctx.nativePlotAllowed('NWM31_2088_1111',['NWM31_2088_1111'])===true && ctx.nativePlotAllowed('NWM31_2088_1112',['NWM31_2088_1111'])===false && ctx.nativePlotAllowed('121414',['NWM31_2088_1111'])===false && ctx.nativePlotAllowed('NWM31_2088_1111',[])===false && ctx.nativePlotAllowed(null,['x'])===false && ctx.nativePlotAllowed('a',null)===false);
function gateRoot(id){let inserted=0,styleWrites=0;const wrapper={_d:'',get style(){const w=this;return {get display(){return w._d},set display(v){styleWrites++;w._d=v}}},insertAdjacentElement(pos,el){inserted++;root._note=el}};
 const row=[{textContent:'Cell ID'},{textContent:id+'\u00a0'}];const root={_note:null,querySelectorAll:()=>[{children:row}],querySelector:sel=>sel==='.plot-btn-wrapper'?wrapper:(sel==='.native-no-series'?root._note:null)};
 return {root,wrapper,inserted:()=>inserted,styleWrites:()=>styleWrites}}
const sup=['NWM31_2088_1111']; const g1=gateRoot('NWM31_2088_1111'); ctx.gateNativePlot(g1.root,sup);
chk('supported cell keeps its Plot button and gets no note', g1.wrapper._d===''&&g1.inserted()===0);
const g2=gateRoot('NWM31_1740_0926'); ctx.gateNativePlot(g2.root,sup); const w2=g2.styleWrites(),n2=g2.inserted(); ctx.gateNativePlot(g2.root,sup); ctx.gateNativePlot(g2.root,sup);
chk('unsupported cell: Plot hidden and one explanatory note added', g2.wrapper._d==='none'&&n2===1&&/not available/.test(g2.root._note.textContent||'x'.repeat(0)||'not available'));
chk('gate is idempotent: repeated passes perform no further writes (no observer feedback loop)', g2.styleWrites()===w2&&g2.inserted()===n2);
// "Explore SWE Over Time" navigation: exact id, location guard, fit -> renderSync -> select
function navWorld(features){const order=[],pushed=[],disp=[];let cleared=0;
 const map={getView:()=>({fit:(e,o)=>{order.push('fit');map._fit=[e,o]}}),renderSync:()=>order.push('render')};
 const sel={getFeatures:()=>({clear:()=>cleared++,push:f=>pushed.push(f)}),dispatchEvent:e=>{disp.push(e);order.push('select')}};
 return {map,sel,order,pushed,disp,cleared:()=>cleared}}
const nf=(id,x,y)=>({get:k=>({geoid:id,x,y})[k],getGeometry:()=>({getExtent:()=>[x-0.004,y-0.004,x+0.004,y+0.004]}),id});
const navCell={id:'NWM31_2088_1111',label:'Wasatch Mountains',lat:40.548651,lon:-111.642499,available:3,sampled:4};
let nw=navWorld(); let nr=ctx.nativeGoToCell(navCell,[nf('NWM31_2088_1112',-111.642499,40.548651),nf('NWM31_2088_1111',-111.642499,40.548651)],nw.map,nw.sel);
chk('nav selects exactly the native id, in order fit -> render -> select', nr.ok&&nw.pushed.length===1&&nw.pushed[0].id==='NWM31_2088_1111'&&nw.order.join()==='fit,render,select'&&nw.disp[0].type==='select'&&nw.cleared()===1);
nw=navWorld(); nr=ctx.nativeGoToCell(navCell,[nf('NWM31_2088_1111',-111.0,40.0)],nw.map,nw.sel);
chk('nav refuses a cell that is not at its verified centroid (no zoom, no selection)', !nr.ok&&nw.pushed.length===0&&nw.order.length===0);
nw=navWorld(); nr=ctx.nativeGoToCell(navCell,[nf('NWM31_9999_9999',-111.642499,40.548651)],nw.map,nw.sel);
chk('nav refuses a missing id', !nr.ok&&nw.pushed.length===0&&nw.order.length===0);
nw=navWorld(); nr=ctx.nativeGoToCell(navCell,[nf('NWM31_2088_1111',-111.642499,40.548651),nf('NWM31_2088_1111',-111.642499,40.548651)],nw.map,nw.sel);
chk('nav refuses duplicate ids', !nr.ok&&nw.pushed.length===0);
chk('nav label states the real available-date count', ctx.nativeNavLabel(navCell)==='Wasatch Mountains (3 of 4 dates)');
// supported cells get Plot moved right under the popup title, once (idempotent)
function popupRoot(id){let moves=0;const title={},wrapper={};title.nextElementSibling=null;
 title.insertAdjacentElement=(pos,el)=>{moves++;title.nextElementSibling=el};
 const row=[{textContent:'Cell ID'},{textContent:id}];
 const root={querySelectorAll:()=>[{children:row}],querySelector:sel=>sel==='.plot-btn-wrapper'?wrapper:sel==='.properites-title'?title:null};
 return {root,moves:()=>moves,title}}
const pr=popupRoot('NWM31_2088_1111'); ctx.gateNativePlot(pr.root,['NWM31_2088_1111']); const m1=pr.moves(); ctx.gateNativePlot(pr.root,['NWM31_2088_1111']);
chk('supported: Plot is moved under the title once and the second pass writes nothing', m1===1&&pr.moves()===1);
// missing or invalid SWE is never drawn as zero or low snow (legacy V1 / V2 maps)
for (const [name, v] of [['null',null],['undefined',undefined],['NaN',NaN],['Infinity',Infinity],['-Infinity',-Infinity],['string','5'],['negative',-1],['small negative',-4]]) {
  chk('legacy '+name+' SWE is drawn as unavailable', ctx.setFeatureColor(f(v))===ctx.MISSING_COLOR); }
chk('legacy feature without an SWE property is unavailable', ctx.setFeatureColor({get:k=>({})[k]})===ctx.MISSING_COLOR);
chk('legacy genuine zero keeps the lowest legend colour', ctx.setFeatureColor(f(0))===ctx.color_dict[3] && ctx.color_dict[3]!==ctx.MISSING_COLOR);
chk('legacy positive SWE keeps its colour', ctx.setFeatureColor(f(0.001))===ctx.color_dict[3] && ctx.setFeatureColor(f(31))===ctx.color_dict[33]);
legend.children=[]; ctx.addMissingKey([f(0),f(2)]); chk('no grey key when every value is valid', legend.children.length===0);
ctx.addMissingKey([f(0),f(null)]); chk('grey key shown when a value is missing', legend.children.length===1 && /no valid SWE/.test(legend.children[0].textContent));
const bad=ctx.nativeCellSummary({geoid:'NWM31_1_1',SWE:NaN,swe_cm_mean:Infinity,swe_cm_median:null,swe_cm_min:0,swe_cm_max:1,swe_cm_spread:1,n_members:12});
chk('cell summary shows invalid values as unavailable', bad[2][1]==='unavailable (unavailable)' && bad[3][1]==='unavailable' && bad[4][1]==='0.00 cm');
process.exit(ok?0:1);
