import datetime
import json
import logging
import pandas as pd
from tethys_sdk.layouts import MapLayout
from tethys_sdk.routing import controller
from django.conf import settings
from django.contrib import messages
from django.utils.html import escape
from django.utils.safestring import mark_safe
from .app import Sweml as app
import geopandas as gpd
# Gizmos
from tethys_sdk.gizmos import DatePicker, SelectInput, MVView

from . import data_access as da
from . import datasets
from . import ensemble_source as ens_source
from . import native_timeseries as native_ts

log = logging.getLogger(__name__)

# Controller base configurations
basemaps = [
    {"ESRI": {"layer": "NatGeo_World_Map"}},
    {"ESRI": {"layer": "World_Street_Map"}},
    {"ESRI": {"layer": "World_Imagery"}},
    {"ESRI": {"layer": "World_Shaded_Relief"}},
    {"ESRI": {"layer": "World_Topo_Map"}},
    "OpenStreetMap",
]
max_zoom = 16
min_zoom = 1

MODEL_OUTPUT_FOLDER_NAME = "swe"


# Native-cell fields no view reads (constant text and a standard deviation). Tethys writes the layer into the page twice,
# so they are left out of the browser copy; the source file and every SWE value are unchanged.
NATIVE_UNUSED_PROPERTIES = ("model", "grid", "viirs_policy", "swe_cm_std")


@controller(name="sweml", app_workspace=True)
class swe(MapLayout):
    app = app
    base_template = "sweml/base.html"
    map_title = "SWE"
    map_subtitle = "SWE 1-km Predictions"
    basemaps = basemaps
    max_zoom = max_zoom
    min_zoom = min_zoom
    show_properties_popup = True
    plot_slide_sheet = True
    template_name = "sweml/swe.html"
    show_legends = True

    @staticmethod
    def get_model_id(request):
        """Public mode serves only the approved Utah datasets, so it is also the default there."""
        return request.GET.get("model_id") or (da.MODEL_UTAH_NWM if datasets.public_mode() else da.MODEL_V1)

    @staticmethod
    def get_requested_date(request):
        """
        The date to show and load. An explicitly requested date is kept as entered (even if unavailable, so the
        error is shown for the date the user chose). With no date, SWEMLv2.0 defaults to its newest available
        date and every other model to today.
        """
        date = request.GET.get("date")
        if date:
            return date
        if datasets.public_mode() or swe.get_model_id(request) == da.MODEL_UTAH_NWM:  # public mode never lists S3
            dates = sorted(datasets.utah_datasets(settings.DEBUG))
            if dates:
                return dates[-1]
        if request.GET.get("model_id") == da.MODEL_V2:
            latest = da.latest_available_date(da.V2_GEOJSON_PREFIX)
            if latest:
                return latest
        return datetime.datetime.today().strftime('%Y-%m-%d')

    def get_context(self, request, *args, **kwargs):
        """
        Create context for the Map Layout view, with an override for the map extents based on date.

        Args:
            request (HttpRequest): The request.
            context (dict): The context dictionary.

        Returns:
            dict: modified context dictionary.
        """

        initial_date = self.get_requested_date(request)
        utah = datasets.utah_datasets(settings.DEBUG)
        is_utah = self.get_model_id(request) == da.MODEL_UTAH_NWM
        dataset = utah.get(initial_date) if is_utah else None  # exact date only: never another date's data

        date_picker = DatePicker(
            name="date",
            display_text="Date",
            autoclose=False,
            format="yyyy-mm-dd",
            start_date="2015-10-01",
            end_date="today",
            start_view="year",
            today_button=False,
            initial=initial_date,
        )

        # keep the dropdown on the model that is actually displayed after the form is submitted
        model_labels = {
            da.MODEL_V1: 'SWEMLv1',
            da.MODEL_REGIONAL_V1: 'Regional Snow Model v1.0',
            da.MODEL_V2: 'SWEMLv2',
            da.MODEL_UTAH_NWM: da.UTAH_NWM_LABEL,
        }
        selected_model_label = model_labels.get(self.get_model_id(request), model_labels[da.MODEL_V1])

        model_options = [
            ('SWEMLv1', 'SWEMLv1.0'),
            ('Regional Snow Model v1.0', 'SWEML_regionalv1.0'),
            ('SWEMLv2', 'SWEMLv2.0'),
        ]
        if datasets.public_mode():
            model_options = []
        if utah or datasets.public_mode():  # experimental product
            model_options.append((da.UTAH_NWM_LABEL, da.MODEL_UTAH_NWM))

        model_id = SelectInput(
            display_text='Select Model',
            name='model_id',
            multiple=False,
            options=model_options,
            initial=[selected_model_label],
            select2_options={
                'placeholder': 'Select a model',
                'allowClear': True
            },
            attributes={"onchange": "regionSelectionVisibility();", "id": "model_id"}
        )

        region_id = SelectInput(
            display_text='Select Region',
            name='region_id',
            multiple=False,
            options=[('Tuolumne Basin', 'Tuolumne_Basin'),
                     ('Upper Colorado River Basin', 'UCRB')],
            initial=['Tuolumne Basin'],
            select2_options={
                'placeholder': 'Select a region',
                'allowClear': True
            },
        )

        # Call Super
        context = super().get_context(request, *args, **kwargs)

        context["date_picker"] = date_picker
        context['model_id'] = model_id
        context['region_id'] = region_id
        context['native_utah'] = bool(dataset)
        context['public_mode'] = datasets.public_mode()
        context['native_plot_cells'], context['native_plot_nav'] = [], []
        if dataset:
            package = dataset if datasets.public_mode() else None
            context['native_plot_cells'] = native_ts.supported_cells(settings.DEBUG, package)
            context['native_plot_nav'] = native_ts.navigation_cells(settings.DEBUG, package)
            day = datetime.date.fromisoformat(dataset['date'])  # the heading date is the dataset's, never template text
            context['native_date'] = f"{day:%B} {day.day}, {day.year}"
            context['native_members'] = dataset['members']
            context['nav_subtitle'] = f"Utah 1-km SWE, {context['native_date']} (experimental)"
        elif is_utah:
            context['nav_subtitle'] = "Utah 1-km SWE: no data for this date"
        elif self.get_model_id(request) == da.MODEL_V2:
            context["nav_subtitle"] = "SWEMLv2.0 SWE Predictions"  # V2 grid is not 1-km
        # historical sample shortcuts: development only, and never beside the Utah product
        context['dev_sample_cells'] = ([] if is_utah or datasets.public_mode()
                                       else ens_source.verified_sample_cells(settings.DEBUG))

        return context

    # Utah's bounding box in EPSG:4326 [west, south, east, north]; only used to frame the experimental Utah product.
    UTAH_EXTENT = [-114.05, 36.99, -109.04, 42.01]

    def build_map_extent_and_view(self, request, *args, **kwargs):
        if self.get_model_id(request) == da.MODEL_UTAH_NWM:
            return MVView(projection="EPSG:4326", extent=self.UTAH_EXTENT, maxZoom=self.max_zoom,
                          minZoom=self.min_zoom), self.UTAH_EXTENT
        return super().build_map_extent_and_view(request, *args, **kwargs)

    def compose_layers(self, request, map_view, app_workspace, *args, **kwargs):
        """
        Add layers to the MapLayout and create associated layer group objects.
        """

        layer_groups = []
        try:
            # http request for user inputs
            model_id = self.get_model_id(request)
            region_id = request.GET.get("region_id")
            date = self.get_requested_date(request)

            if datasets.public_mode() and model_id != da.MODEL_UTAH_NWM:
                raise da.InvalidRequest("This public viewer provides only the Utah native NWM 1-km datasets.")
            if model_id == da.MODEL_UTAH_NWM:
                available = datasets.utah_datasets(settings.DEBUG)
                dataset = available.get(date)
                if not dataset:
                    listed = ", ".join(sorted(available)) or "none"
                    raise da.InvalidRequest(f"No approved Utah prediction is available for {date}. "
                                            f"Available dates: {listed}.")
                layer_name = da.UTAH_NWM_LAYER_NAME
                file_path, local = None, None
            else:
                file_path, layer_name = da.geojson_location(model_id, date, region_id)
                local = da.dev_local_v2_file(settings.DEBUG) if model_id == da.MODEL_V2 else None
            if model_id == da.MODEL_UTAH_NWM:
                # published values are used exactly as exported; native string ids are preserved
                swe_geojson = da.read_local_native_geojson(dataset["geojson"])
                for feature in swe_geojson["features"]:
                    for key in NATIVE_UNUSED_PROPERTIES:
                        feature["properties"].pop(key, None)
                # the experimental/one-date disclosure is shown in the sidebar panel, not in a banner over the popup
            elif local and local[1] == date:
                log.warning("Using local development SWEMLv2.0 file %s for %s", local[0].name, date)
                swe_geojson = da.read_local_geojson(local[0])
                messages.info(request, f"Development mode: SWEMLv2.0 {date} is read from a local file, not S3.")
            else:
                swe_geojson = da.read_geojson(file_path)

            if model_id == da.MODEL_UTAH_NWM:
                display_name = da.UTAH_NWM_LABEL
            elif model_id == da.MODEL_V2:
                # V2 files are used exactly as published; no values are rewritten.
                display_name = "SWEMLv2.0 SWE"
            else:
                # this is to get the rounded SWE values
                try:
                    gdf = gpd.GeoDataFrame.from_features(swe_geojson["features"])
                    gdf["SWE"] = pd.to_numeric(gdf["SWE"], errors="coerce").round(3)  # invalid stays missing
                    gdf["x"] = gdf["x"].round(3)
                    gdf["y"] = gdf["y"].round(3)

                    # convert back to geojson
                    swe_geojson = json.loads(gdf.to_json())
                except (AttributeError, KeyError, TypeError, ValueError) as e:
                    raise da.DataFormatError(f"{file_path} could not be converted: {type(e).__name__}")
                display_name = "SWE 1-km"

            swe_layer = self.build_geojson_layer(
                geojson=swe_geojson,
                layer_name=layer_name,
                layer_title=date,
                layer_variable="swe",
                visible=True,
                selectable=True,
                plottable=(model_id != da.MODEL_UTAH_NWM or bool(native_ts.supported_cells(
                    settings.DEBUG, dataset if datasets.public_mode() else None))),  # native: only with a validated sampled-date package; the page hides Plot for other cells
                show_legend=True,
                # popup only: constant descriptive fields are shown once in the side panel, not in every popup
                excluded_properties=(["x", "y", "date", "model", "grid", "viirs_policy", "swe_cm_std"]
                                     if model_id == da.MODEL_UTAH_NWM else None),
            )

            # Create layer groups
            layer_groups = [
                self.build_layer_group(
                    id="sweml",
                    display_name=display_name,
                    layer_control="checkbox",  # 'checkbox' or 'radio'
                    layers=[
                        swe_layer,
                    ],
                )
            ]

        except da.InvalidRequest as e:
            messages.error(request, escape(str(e)))
        except da.DataUnavailable as e:
            log.warning("SWE data not found: %s", e)
            message = "SWE prediction not available for selected date. <br/> Select a different date"
            if request.GET.get("model_id") == da.MODEL_V2:
                dates = da.list_available_dates(da.V2_GEOJSON_PREFIX)
                if dates:
                    message += "<br/>SWEMLv2.0 dates available: " + ", ".join(dates)
            messages.error(request, mark_safe(message))
        except da.DataAccessError as e:
            log.error("SWE data access failed: %s", e)
            messages.error(request, e.user_message)
        except da.DataFormatError as e:
            log.error("SWE data has an unexpected format: %s", e)
            messages.error(request, "The SWE data for the selected date has an unexpected format.")

        return layer_groups

    @classmethod
    def get_vector_style_map(cls):
        return {
            "Polygon": {
                "ol.style.Style": {
                    "stroke": {"ol.style.Stroke": {"color": "navy", "width": 3}},
                    "fill": {"ol.style.Fill": {"color": "rgba(0, 25, 128, 0.1)"}},
                }
            },
        }

    def get_plot_for_layer_feature(self, request, layer_name, feature_id, layer_data, feature_props, app_workspace,
                                   *args, **kwargs, ):
        """
        Retrieves plot data for given feature on given layer.

        Args:
            layer_name (str): Name/id of layer.
            feature_id (str): ID of feature.
            layer_data (dict): The MVLayer.data dictionary.
            feature_props (dict): The properties of the selected feature.

        Returns:
            str, list<dict>, dict: plot title, data series, and layout options, respectively.
        """

        # everything below comes from the browser: validate it before it reaches a title, a file or an S3 key
        invalid = "The plot request for this cell is not valid.", [], {"yaxis": {"title": "SWE"}}
        if not isinstance(feature_props, dict) or not isinstance(layer_data, dict):
            return invalid

        if datasets.public_mode() and layer_name != da.UTAH_NWM_LAYER_NAME:
            return invalid  # nothing in public mode may reach S3 or development files

        if layer_name == da.UTAH_NWM_LAYER_NAME:
            # One prediction date only: there is no time series, and native ids are never sent to the legacy plots.
            native_id = str(feature_props.get("geoid", ""))
            package = None
            if datasets.public_mode():
                package = datasets.load_datasets().get(str(layer_data.get("popup_title")))
                if not package:
                    return invalid
            try:
                return native_ts.plot_for_cell(settings.DEBUG, native_id, package)
            except ens_source.NoSampleData:
                return da.native_plot_response(feature_props, layer_data.get("popup_title"))
            except ens_source.SourceError as e:
                log.error("Native Utah time-series problem: %s", e)
                return "The native Utah time-series data could not be used.", [], {"yaxis": {"title": "SWE"}}

        try:
            y, x = da.point_coordinates(feature_props)
            year = da.water_year_start(layer_data.get("popup_title"))
        except da.InvalidRequest as e:
            log.warning("Rejected plot request: %s", e)
            return invalid
        start_date = pd.to_datetime(datetime.date(year, 10, 1))
        end_date = pd.to_datetime(datetime.date(year + 1, 9, 30))

        if layer_name == da.V2_LAYER_NAME:
            # V2 buckets hold daily map GeoJSON only. A per-cell ensemble comes solely from the development-only
            # member files named by server environment variables; otherwise no plot is built (V1 is never substituted).
            try:
                sources = ens_source.configured_sources(settings.DEBUG)
                if sources:
                    return ens_source.plot_for_geoid(sources, str(feature_props.get("geoid", "")))
            except ens_source.NoSampleData as e:
                log.warning("No SWEMLv2 sample data: %s", e)
                return ("No verified SWEMLv2 ensemble sample is available for this cell "
                        f"(Lat: {y:.3f} Lon: {x:.3f})", [], {"yaxis": {"title": "SWE"}})
            except ens_source.SourceError as e:
                log.error("SWEMLv2 ensemble source problem: %s", e)
                return "The SWEMLv2 ensemble sample data could not be used.", [], {"yaxis": {"title": "SWE"}}
            return (f"No point time series is available for SWEMLv2.0 at Lat: {y:.3f} Lon: {x:.3f}", [],
                    {"yaxis": {"title": "SWE"}})

        # SWE (V1 and regional V1 point series)
        try:
            file_path = da.point_csv_key(layer_name, year, y, x)
        except da.InvalidRequest as e:
            log.warning("Rejected plot request: %s", e)
            return invalid
        layout = {"yaxis": {"title": "SWE 1-km in inches"}}
        try:
            df = da.parse_point_csv(da.read_object_bytes(file_path))
        except (da.DataUnavailable, da.DataAccessError) as e:
            log.warning("No point time series: %s", e)
            return da.point_failure_title(e, y, x), [], layout
        except da.DataFormatError as e:
            log.error("Point time series %s: %s", file_path, e)
            return "The point data for this cell has an unexpected format.", [], layout

        if layer_name == da.V1_LAYER_NAME:
            mask = (df["date"] > start_date) & (df["date"] <= end_date)
            df = df.loc[mask]
        time_col = df.iloc[:, 0]
        swe_col = df.iloc[:, 1]
        data = [
            {
                "name": "SWE",
                "mode": "lines",
                "x": time_col.tolist(),
                "y": [None if pd.isna(v) else v for v in swe_col.tolist()],  # gaps, never zero
                "line": {"width": 2, "color": "blue"},
            },
        ]

        return f"SWE at Lat: {y:.3f} Lon: {x:.3f}", data, layout
