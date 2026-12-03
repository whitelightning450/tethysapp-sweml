// Runs the real public/js/dev_samples.js against FAKE map objects. Checks the lookup/guard/selection logic only; it
// does not exercise real OpenLayers or a browser.
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const events = [];
const ol = {
    proj: {toLonLat: (c) => c},                       // fake map projection: coordinates are already lon/lat
    extent: {getCenter: (e) => [(e[0] + e[2]) / 2, (e[1] + e[3]) / 2]},
};
const ctx = {$: () => {}, document: {}, ol, console};
vm.createContext(ctx);
vm.runInContext(src + ';this.devGoToSample=devGoToSample;this.devFindFeatureByGeoid=devFindFeatureByGeoid;', ctx);

const feat = (geoid, lon, lat) => ({get: k => k === 'geoid' ? geoid : undefined,
    getGeometry: () => ({getExtent: () => [lon - 0.004, lat - 0.003, lon + 0.004, lat + 0.003]}), geoid});
function world(features, layerName = 'SWE_SWEMLv2.0') {
    const fit = [], pushed = [], dispatched = [], order = []; let cleared = 0;
    const layer = {tethys_data: {layer_name: layerName}, getSource: () => ({getFeatures: () => features})};
    const map = {getLayers: () => ({forEach: fn => fn(layer)}),
                 getView: () => ({fit: (e, o) => { fit.push([e, o]); order.push('fit'); }, getProjection: () => 'EPSG:3857'}),
                 renderSync: () => order.push('render')};
    const sel = {getFeatures: () => ({clear: () => cleared++, push: f => pushed.push(f)}),
                 dispatchEvent: e => { dispatched.push(e); order.push('select'); }};
    return {map, sel, fit, pushed, dispatched, order, cleared: () => cleared};
}
const sample = {label: 'Sierra Nevada', geoid: '121414', lat: 38.135505, lon: -119.499367};
let ok = true; const chk = (n, c) => { console.log(c ? 'PASS' : 'FAIL', n); ok = ok && c; };

// the cell sharing the same rounded x/y but a different geoid must never be chosen
let w = world([feat('8598', -119.499, 38.136), feat('121414', -119.499367, 38.135505)]);
let r = ctx.devGoToSample(sample, w.map, w.sel);
chk('selects the exact geoid', r.ok && w.pushed.length === 1 && w.pushed[0].geoid === '121414');
chk('zooms with a capped max zoom', w.fit.length === 1 && w.fit[0][1].maxZoom === 14);
chk('clears old selection and fires the select event with the feature',
    w.cleared() === 1 && w.dispatched.length === 1 && w.dispatched[0].type === 'select' && w.dispatched[0].selected[0].geoid === '121414');

w = world([feat('1', -119.499, 38.136)]); r = ctx.devGoToSample(sample, w.map, w.sel);
chk('missing geoid -> message, no selection or zoom', !r.ok && w.pushed.length === 0 && w.fit.length === 0);
chk('numeric geoid property still matches', ctx.devFindFeatureByGeoid([{get: () => 121414}], '121414') !== null);
chk('duplicate geoid is refused', ctx.devFindFeatureByGeoid([feat('5', 0, 0), feat('5', 1, 1)], '5') === null);

w = world([feat('121414', -110.0, 40.0)]); r = ctx.devGoToSample(sample, w.map, w.sel);
chk('geoid at the wrong location is not selected', !r.ok && w.pushed.length === 0 && w.fit.length === 0);

w = world([feat('121414', -119.499367, 38.135505)], 'SWE'); r = ctx.devGoToSample(sample, w.map, w.sel);
chk('V1 layer displayed -> no selection', !r.ok && /SWEMLv2/.test(r.message) && w.pushed.length === 0);

w = world([feat('121414', -119.499367, 38.135505)]); r = ctx.devGoToSample(sample, w.map, null);
chk('no select interaction -> zooms, says so', r.ok && w.fit.length === 1 && /click the cell/.test(r.message));

// All three verified samples take the same path: the fitted view must be rendered before the select event opens the
// popup, because the popup overlay auto-pans from the last rendered frame (it moved the map away from Colorado/Oregon).
const samples = [
    {label: 'Sierra Nevada', geoid: '121414', lat: 38.135505, lon: -119.499367},
    {label: 'Colorado Rockies', geoid: '141041', lat: 39.041506, lon: -106.962899},
    {label: 'Oregon', geoid: '7758', lat: 42.55177, lon: -120.772704},
];
for (const s of samples) {
    w = world([feat('1', s.lon + 0.0003, s.lat), feat(s.geoid, s.lon, s.lat)]); r = ctx.devGoToSample(s, w.map, w.sel);
    chk(s.label + ': selects exactly its own geoid', r.ok && w.pushed.length === 1 && w.pushed[0].geoid === s.geoid &&
        w.dispatched.length === 1 && w.dispatched[0].selected[0].geoid === s.geoid);
    chk(s.label + ': view is fitted, then rendered, then selected', w.order.join() === 'fit,render,select');
}
process.exit(ok ? 0 : 1);
