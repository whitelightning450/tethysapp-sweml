let opacity = 0.8;

const color_dict = {
    0: 'rgba(0, 0, 0, 0)',
    3: `rgba(248, 248, 248, ${opacity})`,
    6: `rgba(221, 221, 248, ${opacity})`,
    9: `rgba(194, 194, 248, ${opacity})`,
    12: `rgba(167, 167, 248, ${opacity})`,
    15: `rgba(140, 140, 248, ${opacity})`,
    18: `rgba(113, 113, 248, ${opacity})`,
    21: `rgba(86, 86, 248, ${opacity})`,
    24: `rgba(59, 59, 248, ${opacity})`,
    27: `rgba(30, 30, 248, ${opacity})`,
    30: `rgba(0, 0, 248, ${opacity})`,
    33: `rgba(81, 40, 137, ${opacity})`,
    36: `rgba(100, 45, 144, ${opacity})`,
    39: `rgba(119, 51, 151, ${opacity})`,
    42: `rgba(139, 56, 159, ${opacity})`,
    45: `rgba(158, 62, 166, ${opacity})`,
    48: `rgba(177, 67, 173, ${opacity})`,
    51: `rgba(197, 73, 181, ${opacity})`,
    54: `rgba(216, 78, 188, ${opacity})`,
    57: `rgba(235, 84, 195, ${opacity})`,
    60: `rgba(255, 90, 204, ${opacity})`
};


$(function() { // Wait for the page to load

    var map = TETHYS_MAP_VIEW.getMap();
    var layers = map.getLayers();

    var swe_layer;
    var is_v2 = false;
    var is_native = false;
    layers.forEach(layer => {
        if ("tethys_data" in layer){
            if (layer.tethys_data.layer_name.includes("SWE")) {
                swe_layer = layer;
                is_v2 = layer.tethys_data.layer_name.includes("SWEMLv2.0");
                is_native = layer.tethys_data.layer_name.includes("UtahNWM");
            }
        }
    });
    
    if (swe_layer){
        var features = swe_layer.getSource().getFeatures();

        if (is_native) {
            initNativeUtah(features);
            return;
        }
        
        for (let feature of features) {
            let color = setFeatureColor(feature, is_native);
            let style = new ol.style.Style({
                fill: new ol.style.Fill({
                    color: color,
                }),
            });
            feature.setStyle(style);
        }
    
        // Call the function to create the legend
        createLegend(is_v2, is_native);
        addMissingKey(features);
    }

});

// Native NWM Utah product: values are drawn in inches. The core SWE field is already inches (the ensemble mean); the
// swe_cm_* statistics are centimetres and are divided by 2.54 exactly once. Cells without a finite value stay visibly
// unavailable and are never drawn as zero SWE.
const MISSING_COLOR = 'rgba(150, 150, 150, 0.35)';
const CM_PER_INCH = 2.54;
const NATIVE_STATS = {
    mean:   {label: 'Ensemble mean SWE',   field: 'SWE',           inches: true},
    median: {label: 'Ensemble median SWE', field: 'swe_cm_median', inches: false},
    min:    {label: 'Minimum member SWE',  field: 'swe_cm_min',    inches: false},
    max:    {label: 'Maximum member SWE',  field: 'swe_cm_max',    inches: false},
    spread: {label: 'Model spread (max minus min)', field: 'swe_cm_spread', inches: false},
};

// A usable SWE value is a finite, non-negative number. Zero is valid; anything else is "no value", never zero.
function isValidSwe(v) {
    return typeof v === 'number' && Number.isFinite(v) && v >= 0;
}

// Value in inches, or null when the property is missing or invalid.
function nativeValueInches(feature, stat) {
    const v = feature.get(stat.field);
    if (!isValidSwe(v)) { return null; }
    return stat.inches ? v : v / CM_PER_INCH;
}

// Top of the colour scale for a statistic: its largest loaded value in inches, rounded up to a multiple of 3.
function nativeDomainMax(features, stat) {
    let max = 0;
    for (const f of features) {
        const v = nativeValueInches(f, stat);
        if (v !== null && v > max) { max = v; }
    }
    return Math.max(3, Math.ceil(max / 3) * 3);
}

function nativeColor(feature, stat, domainMax) {
    const v = nativeValueInches(feature, stat);
    if (v === null) { return MISSING_COLOR; }
    return color_dict[Math.min(Math.floor((v / domainMax) * 60 / 3) * 3 + 3, 60)];
}

function nativeLegendLabels(domainMax) {
    return [0, 1, 2, 3, 4, 5, 6].map(i => String(Math.round(domainMax * i / 6 * 10) / 10));
}

// Display labels for the popup rows of a native cell: the unit is always stated (core SWE is inches, swe_cm_* are cm).
const NATIVE_POPUP_LABELS = {
    'Geoid': 'Cell ID', 'Swe': 'Ensemble mean SWE (in)', 'Swe Cm Mean': 'Ensemble mean (cm)',
    'Swe Cm Median': 'Ensemble median (cm)', 'Swe Cm Spread': 'Model spread, max minus min (cm)',
    'Swe Cm Min': 'Minimum member (cm)', 'Swe Cm Max': 'Maximum member (cm)', 'N Members': 'Models in ensemble',
};

function nativePopupLabel(text) {
    return Object.prototype.hasOwnProperty.call(NATIVE_POPUP_LABELS, text) ? NATIVE_POPUP_LABELS[text] : text;
}

// A Plot (sampled-date series) is offered only for cells the server validated; the server rejects every other cell too.
function nativePlotAllowed(cellId, supported) {
    return Array.isArray(supported) && typeof cellId === 'string' && supported.indexOf(cellId) !== -1;
}

function gateNativePlot(root, supported) {
    let cellId = null;
    root.querySelectorAll('table.polygon tr').forEach(row => {
        if (row.children.length > 1 && row.children[0].textContent.trim() === 'Cell ID') {
            cellId = row.children[1].textContent.replace(/\u00a0/g, '').trim();
        }
    });
    const wrapper = root.querySelector('.plot-btn-wrapper');
    if (wrapper && cellId !== null && nativePlotAllowed(cellId, supported)) {
        // supported: put Plot right under the title so it is visible without scrolling the popup (only when not already there)
        const title = root.querySelector('.properites-title');
        if (title && title.nextElementSibling !== wrapper) { title.insertAdjacentElement('afterend', wrapper); }
        return;
    }
    if (!wrapper || cellId === null) { return; }
    // idempotent: this runs inside a MutationObserver, so only write when something still needs to change
    if (wrapper.style.display !== 'none') { wrapper.style.display = 'none'; }
    if (!root.querySelector('.native-no-series')) {
        const note = document.createElement('p');
        note.className = 'native-no-series';
        note.textContent = 'Multi-date predictions are not available for this location.';
        wrapper.insertAdjacentElement('afterend', note);
    }
}

function relabelNativePopup(root) {
    root.querySelectorAll('table.polygon tr').forEach(row => {
        const cell = row.firstElementChild;
        if (!cell) { return; }
        // only write when the label changes: this runs inside a MutationObserver, so an unconditional write re-triggers it forever
        const label = nativePopupLabel(cell.textContent.trim());
        if (cell.textContent !== label) { cell.textContent = label; }
    });
}

// Geographic boxes [west, south, east, north] in degrees, used only to frame the view (no cells or values are named).
const NATIVE_REGIONS = {
    statewide: {label: 'Statewide Utah', bbox: null},
    wasatch: {label: 'Wasatch Mountains', bbox: [-112.0, 40.3, -111.4, 40.9]},
    uinta: {label: 'Uinta Mountains', bbox: [-111.0, 40.5, -109.6, 40.95]},
    tushar: {label: 'Tushar Mountains', bbox: [-112.6, 38.2, -112.1, 38.6]},
};

// Extent in the map projection for a region; statewide (null box) is the extent of the loaded cells.
function nativeRegionExtent(key, loadedExtent, transform) {
    const region = NATIVE_REGIONS[key];
    if (!region) { return null; }
    return region.bbox ? transform(region.bbox) : loadedExtent;
}

const NATIVE_NAV_TOLERANCE_DEG = 0.0005;  // the cell centroid (x, y properties) must match the package's centroid

// Go to one validated time-series cell: find it by exact native id, check its location, frame it, render the new
// view, then select it (fit -> renderSync -> select, so the popup auto-pan works from the rendered frame).
function nativeGoToCell(cell, features, map, selectInteraction) {
    const matches = features.filter(f => String(f.get('geoid')) === String(cell.id));
    if (matches.length !== 1) {
        return {ok: false, message: cell.id + ' is not (uniquely) in the displayed layer.'};
    }
    const feature = matches[0];
    if (Math.abs(feature.get('x') - cell.lon) > NATIVE_NAV_TOLERANCE_DEG || Math.abs(feature.get('y') - cell.lat) > NATIVE_NAV_TOLERANCE_DEG) {
        return {ok: false, message: cell.id + ' is not at its verified location; not selected.'};
    }
    map.getView().fit(feature.getGeometry().getExtent(), {padding: [80, 80, 80, 80], maxZoom: 13});
    map.renderSync();
    const selected = selectInteraction.getFeatures();
    selected.clear();
    selected.push(feature);
    selectInteraction.dispatchEvent({type: 'select', selected: [feature], deselected: []});
    return {ok: true, message: cell.label + ': ' + cell.id + ' selected. Click Plot.'};
}

function nativeNavLabel(cell) {
    return cell.label + ' (' + cell.available + ' of ' + cell.sampled + ' dates)';
}

function nativeCellSummary(props) {
    const cm = k => (isValidSwe(props[k]) ? props[k].toFixed(2) + ' cm' : 'unavailable');
    const inch = isValidSwe(props.SWE) ? props.SWE.toFixed(2) + ' in' : 'unavailable';
    return [
        ['Cell', String(props.geoid)], ['Prediction date', String(props.date)],
        ['Ensemble mean SWE', inch + ' (' + cm('swe_cm_mean') + ')'],
        ['Ensemble median SWE', cm('swe_cm_median')], ['Minimum member', cm('swe_cm_min')],
        ['Maximum member', cm('swe_cm_max')], ['Model spread (max minus min)', cm('swe_cm_spread')],
        ['Models in ensemble', String(props.n_members)],
    ];
}

function initNativeUtah(features) {
    const domains = {};
    for (const key of Object.keys(NATIVE_STATS)) { domains[key] = nativeDomainMax(features, NATIVE_STATS[key]); }
    let apply = function(key) {
        const stat = NATIVE_STATS[key];
        for (const feature of features) {
            feature.setStyle(new ol.style.Style({fill: new ol.style.Fill({color: nativeColor(feature, stat, domains[key])})}));
        }
        const legendDiv = document.getElementById('legend');
        legendDiv.innerHTML = '';
        createLegend(false, true, {label: stat.label, max: domains[key]});
    };
    document.getElementById('legend').classList.add('legend-native');
    let nav = [];
    try { nav = JSON.parse(document.getElementById('native-plot-nav').textContent); } catch (e) { nav = []; }
    function addTimeSeriesKey() {
        if (!nav.length) { return; }
        const key = document.createElement('div');
        key.id = 'legend-timeseries-key';
        key.innerHTML = '<span class="ts-ring-swatch"></span> Orange ring: multi-date predictions available';
        document.getElementById('legend').appendChild(key);
    }
    const origApply = apply;
    apply = function(k) { origApply(k); addTimeSeriesKey(); };
    apply('mean');
    // frame the loaded cells (data-driven extent) so Utah fills the map and clears the top bar
    const view = TETHYS_MAP_VIEW.getMap().getView();
    view.fit(features.reduce((ext, f) => ol.extent.extend(ext, f.getGeometry().getExtent()), ol.extent.createEmpty()),
             {padding: [60, 20, 20, 20]});
    const statewide = features.reduce((ext, f) => ol.extent.extend(ext, f.getGeometry().getExtent()), ol.extent.createEmpty());
    const regionBox = document.getElementById('native-region-buttons');
    if (regionBox) {
        Object.keys(NATIVE_REGIONS).forEach(key => {
            const b = document.createElement('button');
            b.type = 'button'; b.className = 'btn btn-default btn-sm'; b.style.marginRight = '6px'; b.style.marginBottom = '4px';
            b.textContent = NATIVE_REGIONS[key].label;
            b.addEventListener('click', () => {
                const ext = nativeRegionExtent(key, statewide, bbox => ol.proj.transformExtent(bbox, 'EPSG:4326', view.getProjection()));
                view.fit(ext, {padding: [60, 20, 20, 20], maxZoom: 14});
            });
            regionBox.appendChild(b);
        });
    }
    const popup = document.getElementById('properties-popup-content');
    const timeBox = document.getElementById('native-time-buttons');
    const status = document.getElementById('native-time-status');
    const mapObj = TETHYS_MAP_VIEW.getMap();
    nav.forEach(cell => {
        // click-through ring marking the cell on every zoom level (pointer-events: none, so it never blocks selection)
        const ring = document.createElement('div');
        ring.className = 'ts-ring';
        ring.title = cell.label + ' (' + cell.id + ')';
        mapObj.addOverlay(new ol.Overlay({element: ring, position: ol.proj.fromLonLat([cell.lon, cell.lat]), positioning: 'center-center', stopEvent: false}));
        if (!timeBox) { return; }
        const b = document.createElement('button');
        b.type = 'button'; b.className = 'btn btn-default btn-sm'; b.style.marginRight = '6px'; b.style.marginBottom = '4px';
        b.textContent = nativeNavLabel(cell);
        b.addEventListener('click', () => {
            const r = nativeGoToCell(cell, features, mapObj, TETHYS_MAP_VIEW.getSelectInteraction());
            if (status) { status.textContent = r.message; }
        });
        timeBox.appendChild(b);
    });
    let supported = [];
    try { supported = JSON.parse(document.getElementById('native-plot-cells').textContent); } catch (e) { supported = []; }
    if (popup && window.MutationObserver) {
        new MutationObserver(() => { relabelNativePopup(popup); gateNativePlot(popup, supported); })
            .observe(popup, {childList: true, subtree: true});
    }
    const select = document.getElementById('native-stat-select');
    if (select) { select.addEventListener('change', () => apply(select.value)); }
    const info = document.getElementById('native-cell-info');
    TETHYS_MAP_VIEW.getSelectInteraction().on('select', e => {
        if (!info) { return; }
        info.innerHTML = '';
        if (!e.selected || !e.selected.length) { return; }
        for (const [k, v] of nativeCellSummary(e.selected[0].getProperties())) {
            const row = document.createElement('div');
            row.textContent = k + ': ' + v;
            info.appendChild(row);
        }
    });
}

function setFeatureColor(feature) {
    
    let swe = feature.get('SWE');
    if (!isValidSwe(swe)) { return MISSING_COLOR; }

    // values above the top of the legend (60) use the top color instead of an undefined fill
    let key = Math.min(Math.floor(swe / 3) * 3 + 3, 60);
    return color_dict[key];
}

// Explain the grey cells, only when the layer has any.
function addMissingKey(features) {
    if (features.every(f => isValidSwe(f.get('SWE')))) { return; }
    const key = document.createElement('div');
    key.textContent = 'Grey: no valid SWE value';
    document.getElementById('legend').appendChild(key);
}

function createLegend(is_v2, is_native, native_info) {
    // Create legend container
    let legendDiv = document.getElementById('legend');

    // Add title to legend
    let legendTitle = document.createElement('div');
    // SWEMLv2.0 units are not confirmed, so no unit is claimed for it
    legendTitle.innerHTML = is_native ? 'Snow Water Equivalent (SWE), inches: ' + native_info.label : is_v2 ? 'Snow Water Equivalent (SWE), units to be confirmed' : 'Snow Water Equivalent (SWE)';
    legendTitle.id = 'legend-title';
    legendDiv.appendChild(legendTitle);

    // Create color ramp
    let colorRamp = document.createElement('div');
    colorRamp.id = 'legend-color-ramp';
    colorRamp.style.background = createColorGradient(color_dict);
    legendDiv.appendChild(colorRamp);

    // Create labels container
    let labelsDiv = document.createElement('div');
    labelsDiv.id = 'legend-labels';

    // Create labels
    let labelValues = is_native ? nativeLegendLabels(native_info.max) : [0, 10, 20, 30, 40, 50, 60]; // Adjust label positions as needed
    for (let value of labelValues) {
        let label = document.createElement('div');
        label.innerText = is_native ? `${value}` : is_v2 ? `${value}` : `${value} in`;
        labelsDiv.appendChild(label);
    }

    legendDiv.appendChild(labelsDiv);

    // Add legend to the map container
    document.getElementById('map_view').appendChild(legendDiv);
}

function createColorGradient(color_dict) {
    let keys = Object.keys(color_dict).sort((a, b) => a - b);
    let gradientColors = [];

    for (let key of keys) {
        let color = color_dict[key];
        let percentage = (key / 60) * 100; // Assuming max value is 60
        gradientColors.push(`${color} ${percentage}%`);
    }

    // Create linear gradient CSS string
    let gradientString = `linear-gradient(to right, ${gradientColors.join(', ')})`;
    return gradientString;
}
    
function regionSelectionVisibility(){
    let model_id = document.getElementById("model_id").value;
    let region_id = document.getElementById("region-id-div");
    if (model_id === "SWEML_regionalv1.0"){
        region_id.style.display = "block";
    } else{
        region_id.style.display = "none";
    }
}