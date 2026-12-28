# tethysapp-sweml

A Tethys Platform app that maps snow water equivalent (SWE) predictions from the SWEML machine-learning models.

## Products

| Product | Grid | Data source | Status |
|---|---|---|---|
| SWEMLv1.0, regional SWEMLv1 (Tuolumne, UCRB) | 1 km | S3 | Existing; needs S3 access |
| SWEMLv2.0 daily maps | set by the published file (the April 15, 2026 development file uses 750 m cells) | S3 | Map only; units are not declared in the file |
| SWEMLv2.0 cell ensemble plots | 750 m sample cells | local development files | Development only |
| Utah NWM 1-km (March 5, 2013; 12 models) | native NWM 1 km | local development file | Experimental, development only |
| Utah sampled-date plots (4 cells, 4 dates) | native NWM 1 km | local development files | Experimental, development only |

Operational WY2027 predictions are **not** supported yet. The app is not publicly deployed from this repository.

## Install

Needs Tethys Platform 4. From the repository root, in your Tethys environment:

    tethys install -d

Dependencies are listed in `install.yml`. Tests also need `pytest`, `moto` and, for the JavaScript checks, Node.js.

    pytest tethysapp/sweml/tests

## Configuration

AWS credentials come from the standard AWS chain. Never commit them.

| Variable | Purpose |
|---|---|
| `SWEML_BUCKET_NAME` | S3 bucket (default `national-snow-model`) |
| `SWEML_AWS_ACCESS_KEY_ID`, `SWEML_AWS_SECRET_ACCESS_KEY` | Keys for reading the bucket; when both are set they win over everything below |
| `SWEML_S3_READER_ROLE_ARN` | Role to assume for reading the bucket (the CIROH portal sets it); unset uses the credentials as they are |
| `SWEML_S3_READER_EXTERNAL_ID` | ExternalId for that role, if its trust policy requires one |
| `SWEML_V2_GEOJSON_PREFIX` | Prefix of SWEMLv2.0 daily maps, named `SWE_<YYYY-MM-DD>.geojson` |

The following are ignored unless Tethys `DEBUG` is on. Files stay outside the repository.

| Variable | Local file(s) |
|---|---|
| `SWEML_DEV_LOCAL_V2_GEOJSON` | one SWEMLv2.0 map |
| `SWEML_DEV_V2_MAPPING_CSV`, `SWEML_DEV_V2_MEMBERS_CSV` | sample cell ensemble |
| `SWEML_DEV_UTAH_NWM_GEOJSON` | Utah map; the date is taken from the file name |
| `SWEML_DEV_UTAH_NWM_TIMESERIES` | Utah sampled-date package; unset it when the map is a different product |

Set `DEBUG` to false on any shared or public server. Tethys defaults it to true.

`SWEML_DATASET_REGISTRY` (not DEBUG-dependent) switches to a read-only public mode that serves only approved Utah
datasets; see [docs/dataset-registry.md](docs/dataset-registry.md). A date without a registered dataset is reported as unavailable.

## Units and limitations

- Utah map values are inches (`swe_cm_mean / 2.54`); the file also carries centimetres. Utah plots are in centimetres.
- Model spread is disagreement among models, not a confidence interval.
- Cells without a prediction are not drawn. Excluded cells are not necessarily snow-free.
- The 12 Utah members include the 2013 hold-out model, so agreement among them is not independent validation.
- Predictive accuracy of the Utah product has not been independently established.
- No SWEMLv2.0 coverage of the Upper Colorado or Upper Snake basins is claimed.

## Screenshots

Taken from the app running locally in development mode with the historical files above.
