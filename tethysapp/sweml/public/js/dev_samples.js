// Development-only navigation to the verified SWEMLv2 sample cells. The page only includes this file when the server
// is in DEBUG mode with the dev ensemble data configured. Cells are located by their exact `geoid` property, and the
// found polygon's location is checked against the sample's coordinates before it is selected.
const DEV_SAMPLE_MAX_ZOOM = 14;
const DEV_SAMPLE_TOLERANCE_DEG = 0.001; // a cell is about 0.0085 degrees wide, so this still identifies one cell

function devFindFeatureByGeoid(features, geoid) {
    const matches = features.filter(f => String(f.get('geoid')) === String(geoid));
    return matches.length === 1 ? matches[0] : null;
}

function devFindV2Layer(map) {
    let found = null;
    map.getLayers().forEach(layer => {
        if ("tethys_data" in layer && layer.tethys_data.layer_name &&
            layer.tethys_data.layer_name.includes("SWEMLv2.0")) {
            found = layer;
        }
    });
    return found;
}

function devGoToSample(sample, map, selectInteraction) {
    const layer = devFindV2Layer(map);
    if (!layer) {
        return {ok: false, message: "The SWEMLv2 layer is not displayed. Choose SWEMLv2, date 2026-04-15, and click Update Map."};
    }
    const feature = devFindFeatureByGeoid(layer.getSource().getFeatures(), sample.geoid);
    if (!feature) {
        return {ok: false, message: "geoid " + sample.geoid + " is not in the displayed layer. Use date 2026-04-15 (the corrected GeoJSON)."};
    }
    const extent = feature.getGeometry().getExtent();
    const view = map.getView();
    const centre = ol.proj.toLonLat(ol.extent.getCenter(extent), view.getProjection());
    if (Math.abs(centre[0] - sample.lon) > DEV_SAMPLE_TOLERANCE_DEG || Math.abs(centre[1] - sample.lat) > DEV_SAMPLE_TOLERANCE_DEG) {
        return {ok: false, message: "geoid " + sample.geoid + " exists but is not at the verified location; not selected."};
    }
    view.fit(extent, {padding: [80, 80, 80, 80], maxZoom: DEV_SAMPLE_MAX_ZOOM});
    if (!selectInteraction) {
        return {ok: true, message: sample.label + ": zoomed to geoid " + sample.geoid + ", but selection is unavailable; click the cell."};
    }
    // The popup overlay auto-pans using the last rendered frame. Render the fitted view first, otherwise it pans from the
    // previous view and can move the map away from the selected cell (seen for Colorado and Oregon, not Sierra Nevada).
    map.renderSync();
    const selected = selectInteraction.getFeatures();
    selected.clear();
    selected.push(feature);
    // Tethys listens for the select event to build the popup (with the Plot button); programmatic selection does not fire it
    selectInteraction.dispatchEvent({type: 'select', selected: [feature], deselected: []});
    return {ok: true, message: sample.label + ": selected geoid " + sample.geoid + ". Click Plot in the popup."};
}

$(function() {
    const data = document.getElementById('dev-sample-cells');
    const buttons = document.getElementById('dev-sample-buttons');
    const status = document.getElementById('dev-sample-status');
    if (!data || !buttons || !status) { return; }
    JSON.parse(data.textContent).forEach(sample => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-default btn-sm';
        button.style.marginRight = '6px';
        button.textContent = sample.label + ' (' + sample.geoid + ')';
        button.addEventListener('click', function() {
            const result = devGoToSample(sample, TETHYS_MAP_VIEW.getMap(), TETHYS_MAP_VIEW.getSelectInteraction());
            status.textContent = result.message;
        });
        buttons.appendChild(button);
    });
});
