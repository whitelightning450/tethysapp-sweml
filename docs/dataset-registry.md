# Dataset registry and public mode (proposed contract, to be agreed with the CHPC pipeline)

Set `SWEML_DATASET_REGISTRY` to a registry file to serve approved Utah native NWM 1-km datasets read-only.
Unset (the default), nothing changes. When set, only these datasets are served, S3 is never read, and DEBUG is
not needed. The registry and data files must be outside the repository, and every data path must be inside the folder that
holds the registry. `dataset_id` and `date` must each be unique. Visitors choose by date; they cannot name a file. A failing entry is skipped and logged.
A date with no accepted dataset shows "not available"; another date's data is never substituted.

```json
{"datasets": [{
  "dataset_id": "<unique name>",
  "date": "YYYY-MM-DD",
  "domain": "<geographic domain>",
  "grid": "NWM-v3.1-CONUS-1km",
  "resolution_m": 1000,
  "model_version": "<model and version>",
  "members": ["<identity of each ensemble member>"],
  "units": {"SWE": "in", "swe_cm_mean": "cm", "swe_cm_median": "cm", "swe_cm_min": "cm",
            "swe_cm_max": "cm", "swe_cm_spread": "cm"},
  "missing_data": "<what an absent cell or null value means>",
  "cell_count": 0,
  "geojson": "/absolute/path/file.geojson",
  "sha256": "<of the GeoJSON>",
  "source": "<producing run or pipeline commit>",
  "validation_status": "accepted",
  "publication_approved": true,
  "timeseries": "/absolute/path/package (optional)"
}]}
```

Each GeoJSON feature needs a unique string `geoid` (`NWM31_<row>_<col>`), `date` equal to the entry's date,
`n_members` equal to the number of members, and the six unit fields as non-negative numbers or null.
`validation_status` and `publication_approved` are statements by the person who writes the entry; the app cannot
check them. All five statistics are required: the app computes none that are missing.
The optional time-series package must include the dataset's date, has its own checksum manifest, and currently
requires 12 members.

## Anonymous access
The app needs no change: Tethys skips login when the portal setting `TETHYS_PORTAL_CONFIG: ENABLE_OPEN_PORTAL`
is true. That setting affects the whole portal, so enable it only on a portal approved for public use and only
together with a registry; without one, anonymous visitors could trigger S3 reads with the server's credentials.
