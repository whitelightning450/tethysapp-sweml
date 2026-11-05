import datetime
import io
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
from tethys_sdk.gizmos import DatePicker, SelectInput

from . import data_access as da
from . import ensemble_source as ens_source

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
    def get_requested_date(request):
        """
        The date to show and load. An explicitly requested date is kept as entered (even if unavailable, so the
        error is shown for the date the user chose). With no date, SWEMLv2.0 defaults to its newest available
        date and every other model to today.
        """
        date = request.GET.get("date")
        if date:
            return date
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
        }
        selected_model_label = model_labels.get(request.GET.get("model_id"), model_labels[da.MODEL_V1])

        model_id = SelectInput(
            display_text='Select Model',
            name='model_id',
            multiple=False,
            options=[
                ('SWEMLv1', 'SWEMLv1.0'),
                ('Regional Snow Model v1.0', 'SWEML_regionalv1.0'),
                ('SWEMLv2', 'SWEMLv2.0'),
            ],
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

        return context

    def compose_layers(self, request, map_view, app_workspace, *args, **kwargs):
        """
        Add layers to the MapLayout and create associated layer group objects.
        """

        layer_groups = []
        try:
            # http request for user inputs
            model_id = request.GET.get("model_id") or da.MODEL_V1
            region_id = request.GET.get("region_id")
            date = self.get_requested_date(request)

            file_path, layer_name = da.geojson_location(model_id, date, region_id)
            local = da.dev_local_v2_file(settings.DEBUG) if model_id == da.MODEL_V2 else None
            if local and local[1] == date:
                log.warning("Using local development SWEMLv2.0 file %s for %s", local[0].name, date)
                swe_geojson = da.read_local_geojson(local[0])
                messages.info(request, f"Development mode: SWEMLv2.0 {date} is read from a local file, not S3.")
            else:
                swe_geojson = da.read_geojson(file_path)

            if model_id == da.MODEL_V2:
                # V2 files are used exactly as published; no values are rewritten.
                display_name = "SWEMLv2.0 SWE"
            else:
                # this is to get the rounded SWE values
                gdf = gpd.GeoDataFrame.from_features(swe_geojson["features"])
                gdf["SWE"] = gdf["SWE"].round(3)
                gdf["x"] = gdf["x"].round(3)
                gdf["y"] = gdf["y"].round(3)

                # convert back to geojson
                swe_geojson = json.loads(gdf.to_json())
                display_name = "SWE 1-km"

            swe_layer = self.build_geojson_layer(
                geojson=swe_geojson,
                layer_name=layer_name,
                layer_title=date,
                layer_variable="swe",
                visible=True,
                selectable=True,
                plottable=True,
                show_legend=True,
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
            messages.error(request, da.ACCESS_ERROR_MESSAGE)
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

        # Get the feature id
        x = feature_props.get("x")
        y = feature_props.get("y")
        date = datetime.datetime.strptime(layer_data["popup_title"], "%Y-%m-%d")
        if date.month >= 10:
            start_date = pd.to_datetime(datetime.date(date.year, 10, 1))
            end_date = pd.to_datetime(datetime.date(date.year + 1, 9, 30))
        else:
            start_date = pd.to_datetime(datetime.date(date.year - 1, 10, 1))
            end_date = pd.to_datetime(datetime.date(date.year, 9, 30))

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

        # SWE
        if "SWE" in layer_name:
            layout = {"yaxis": {"title": "SWE 1-km in inches"}}

            # S3 path for csv files
            if layer_name == da.V1_LAYER_NAME:
                csv_directory = da.V1_CSV_PREFIX
            else:
                region_id = layer_name[4:]
                year = start_date.year
                csv_directory = f"SWEMLv1Regional/{region_id}/{year}/Data/csv"

            file = f"swe_1000m_{y:.3f}_{x:.3f}.csv"
            file_path = f"{csv_directory}/{file}"
            try:
                file_content = io.BytesIO(da.read_object_bytes(file_path))
            except da.DataUnavailable as e:
                log.warning("No point time series: %s", e)
                return da.point_failure_title(e, y, x), [], layout
            except da.DataAccessError as e:
                log.error("Point time series access failed: %s", e)
                return da.point_failure_title(e, y, x), [], layout

            # Parse with Pandas
            df = pd.read_csv(file_content)
            df.date = pd.to_datetime(df.date)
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
                    "y": swe_col.tolist(),
                    "line": {"width": 2, "color": "blue"},
                },
            ]

            return f"SWE at Lat: {y:.3f} Lon: {x:.3f}", data, layout
