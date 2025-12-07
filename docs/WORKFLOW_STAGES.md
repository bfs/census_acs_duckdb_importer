# Workflow Stages

This document explains each stage of the data processing pipeline, including inputs, outputs, and database tables created.

## Pipeline Overview

```
download-acs → download-tiger → parse-acs → load → percentiles → json-summaries → create-production
```

## Stage 1: download-acs

**Command**: `python -m src.main download-acs [--year YEAR]`

**Purpose**: Downloads ACS 5-year summary file ZIP archive from Census Bureau

**Inputs**:
- Optional year parameter (auto-detects latest year if omitted)

**Outputs**:
- `working/acs_{year}/acs_{year}_5yr_data.zip` - Downloaded ZIP file containing DAT files

**Details**:
- Probes Census Bureau server to find latest available year
- Downloads single ZIP file (~5-10GB) containing all DAT files, table_shells.txt, and geography.txt
- Does not extract ZIP (DAT files are read directly from ZIP)

## Stage 2: download-tiger

**Command**: `python -m src.main download-tiger [--year YEAR] [--level LEVEL]`

**Purpose**: Downloads TIGER geographic boundary shapefiles

**Inputs**:
- Optional year parameter (uses ACS year if omitted)
- Optional level parameter (downloads all enabled levels if omitted)

**Outputs**:
- `working/tiger_{year}/*.zip` - TIGER shapefile ZIP archives (one per geographic level and state)

**Details**:
- Enabled geographic levels configured in `config/tiger_levels.toml`
- Default levels: state (040), county (050), tract (140), block group (150), CBSA (310), ZIP code (860)
- Downloads state-specific files for tract and block group levels
- Downloads national files for state, county, CBSA, and ZIP code levels

## Stage 3: parse-acs

**Command**: `python -m src.main parse-acs --year YEAR [--output PATH] [--test-mode]`

**Purpose**: Parses DAT files from ZIP into unified gzipped CSV format

**Inputs**:
- `working/acs_{year}/acs_{year}_5yr_data.zip`
- `working/table_shells.txt` (metadata for table structure)

**Outputs**:
- `output/acs_unified_{year}.csv.gz` - Unified CSV with pipe delimiters

**CSV Columns**:
- `GEO_ID` - Census geographic identifier
- `Table ID` - ACS table identifier (e.g., B01001)
- `Unique ID` - Combined table + line identifier
- `Line` - Line number within table
- `E`, `EA`, `M`, `MA`, `PE`, `PEA`, `PM`, `PMA`, `SS` - Estimate and margin columns

**Details**:
- Filters rows based on enabled TIGER levels (drops unused summary levels)
- Processes ~500 DAT files directly from ZIP
- Output is ~20-30GB compressed

## Stage 4: load

**Command**: `python -m src.main load --year YEAR [--test-mode] [--data-path PATH]`

**Purpose**: Loads unified CSV and TIGER shapefiles into staging database

**Inputs**:
- `output/acs_unified_{year}.csv.gz`
- `working/tiger_{year}/*.zip`
- `working/table_shells.txt`

**Outputs**:
- `output/census_acs.staging.load.db` - Staging database

**Tables Created**:
- `acs_unified_{year}` - Main ACS data table (~3.2B rows)
- `table_metadata` - Metadata from table_shells.txt (Title, Universe, Label per Unique ID)
- `tiger_{level}_{year}` - One table per TIGER level with geometries
- `acs_readable_{year}` - View joining ACS data with metadata

**Details**:
- Uses DuckDB native CSV loader for fast import
- TIGER shapefiles loaded via DuckDB spatial extension
- Index created on table_metadata(Unique ID) for joins

## Stage 5: percentiles

**Command**: `python -m src.main percentiles [--year YEAR] [--test-mode]`

**Purpose**: Calculates percentile rankings for all ACS estimates

**Inputs**:
- Attaches to `census_acs.staging.load.db` (read-only)

**Outputs**:
- `output/census_acs.staging.percentiles.db` - Staging database

**Tables Created**:
- `acs_with_percentiles_{year}` - ACS data with percentile columns (~3.2B rows)
- `acs_percentiles_readable_{year}` - View with metadata joined

**Columns Added**:
- `national_percentile` - Percentile rank across all geographies for this UID
- `state_percentile` - Percentile rank within state (NULL for state-level records)
- `county_percentile` - Percentile rank within county (NULL for non-county records)
- Plus: `summary_level`, `state_fips`, `county_fips`, `census_tract_fips`, `block_group_fips` (parsed from GEO_ID)

**Algorithm**:
- Uses hash-based partitioning (default: 96 partitions) to process data in chunks
- Each partition calculates PERCENT_RANK() window functions independently
- Partitions combined into final table
- Validates no NULL rows in output

**Details**:
- Memory-intensive operation (configured for 20GB memory, 16 threads by default)
- Processing time: ~1-2 hours depending on hardware
- Test mode uses 2 partitions for faster validation

## Stage 6: json-summaries

**Command**: `python -m src.main json-summaries [--year YEAR] [--test-mode] [--table-list PATH]`

**Purpose**: Creates JSON-formatted summaries of ACS data by geography

**Inputs**:
- Attaches to `census_acs.staging.load.db` and `census_acs.staging.percentiles.db` (read-only)
- Optional `config/table_list.csv` - Filters which ACS tables to include

**Outputs**:
- `output/census_acs.staging.json_summaries.db` - Staging database

**Tables Created**:
- `geo_summary_lookup_{year}` - JSON summaries indexed by GEO_ID and Universe

**Columns**:
- `GEO_ID` - Geographic identifier
- `Universe` - Table universe (e.g., "Total population")
- `Title` - Table title
- `labels_data` - JSON object mapping labels to {estimate, percentiles}

**JSON Structure**:
```json
{
  "Male": {
    "estimate": 150000,
    "national_percentile": 0.75,
    "state_percentile": 0.60,
    "county_percentile": 0.45
  },
  "Female": { ... }
}
```

**Details**:
- Also uses hash-based partitioning for memory efficiency
- Table filtering allows creating domain-specific databases (e.g., housing-only)
- Processing time: ~30-60 minutes

## Stage 7: create-production

**Command**: `python -m src.main create-production --year YEAR`

**Purpose**: Creates final production-ready databases with normalized schema

**Inputs**:
- `census_acs.staging.load.db` (for TIGER geometries)
- `census_acs.staging.percentiles.db` (for percentile data)
- `census_acs.staging.json_summaries.db` (for JSON summaries)

**Outputs**:
- `output/census_acs.production.percentiles.db` - Production database (~200GB)
- `output/census_acs.production.json_summaries.db` - Production database (~50GB)

### Percentiles Database

**Tables**:
- `acs_with_percentiles` - Normalized column names (snake_case)
- `table_metadata` - Normalized metadata table
- `tiger_geometries` - Unified TIGER table across all summary levels

**Views**:
- `acs_percentiles_readable` - Percentiles with metadata (no geography)
- `acs_percentiles_with_geo` - Percentiles with metadata and TIGER geometries

**Indexes**:
- `table_metadata(unique_id)` - Fast metadata lookups
- `tiger_geometries(geo_id)` - Fast geography joins
- `tiger_geometries USING RTREE(geom)` - Spatial index for point-in-polygon queries

### JSON Summaries Database

**Tables**:
- `geo_summary_lookup` - JSON summaries with normalized columns
- `tiger_geometries` - Same unified TIGER table

**Views**:
- `geo_lookup` - Joins summaries with TIGER geometries for spatial queries

**Indexes**:
- `geo_summary_lookup(geo_id, universe)` - Fast summary lookups
- `tiger_geometries(geo_id)` - Fast geography joins
- `tiger_geometries USING RTREE(geom)` - Spatial index

**Details**:
- Column names normalized: `GEO_ID` → `geo_id`, `"Table ID"` → `table_id`, etc.
- TIGER geometries unified: single table instead of per-level tables
- Staging databases can be deleted after this step to save space
- Production databases optimized for query performance

## Managing Staging Databases

Staging databases can be inspected and removed manually:

```bash
# View staging database sizes
ls -lh output/census_acs.staging.*.db

# Remove all staging databases after production creation
rm output/census_acs.staging.*.db

# Remove specific staging database
rm output/census_acs.staging.load.db
```

## Dependencies

Each stage depends on outputs from previous stages:

```
download-acs → parse-acs → load → percentiles
                             ↓         ↓
download-tiger → load → json-summaries
                                       ↓
                                create-production
```

- `parse-acs` requires `download-acs`
- `load` requires `parse-acs` and `download-tiger`
- `percentiles` requires `load`
- `json-summaries` requires `load` and `percentiles`
- `create-production` requires `load`, `percentiles`, and `json-summaries`

