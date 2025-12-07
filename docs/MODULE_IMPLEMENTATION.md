# Module Implementation Guide

Technical implementation details for each module to enable reimplementation.

## Module: main.py

**Purpose**: CLI interface using Click framework

**Key Functions**:
- `cli()` - Main command group with global options (log-level, log-file)
- Command functions: `download_acs()`, `download_tiger()`, `parse_acs()`, `load()`, `percentiles()`, `json_summaries()`, `create_production()`

**Implementation Pattern**:
- Each command function decorated with `@cli.command()` and `@click.option()` decorators
- Commands instantiate appropriate handler classes and call processing methods
- Error handling with user-friendly click.echo() messages
- Automatic year detection when not specified

**Configuration**:
- Imports settings from `config.settings`
- Database paths determined via `settings.get_database_path()`

## Module: downloader.py

**Purpose**: Downloads ACS 5-year summary ZIP files from Census Bureau

**Key Class**: `CensusDataDownloader`

**Methods**:
- `find_latest_acs_year()` - Probes Census server URLs to find latest available year
- `download_acs_data(year)` - Downloads ZIP file with progress tracking
- `extract_acs_data(zip_path)` - Extracts ZIP to working directory (optional)
- `get_acs_file_info(extract_dir)` - Catalogs extracted files by type

**Algorithm**:
- Year detection: Tests URLs from current year backwards until valid response
- Download: Uses `requests` with streaming and `tqdm` progress bar
- Validation: Checks Content-Length header matches downloaded size
- Output path: `working/acs_{year}/acs_{year}_5yr_data.zip`

**Dependencies**: `requests`, `tqdm`

## Module: tiger_downloader.py

**Purpose**: Downloads TIGER geographic boundary shapefiles

**Key Class**: `TIGERDownloader`

**Methods**:
- `get_available_tiger_levels(year)` - Reads enabled levels from tiger_levels.toml
- `download_tiger_data(year, level)` - Downloads shapefiles for specified level(s)
- `_download_tiger_file(url, output_path)` - Individual file download with progress

**Algorithm**:
- Reads `config/tiger_levels.toml` to determine which summary levels to download
- Constructs URLs based on TIGER naming conventions
- State-specific files for tract (140) and block group (150)
- National files for state (040), county (050), CBSA (310), ZIP code (860)
- Output path: `working/tiger_{year}/*.zip`

**TIGER URL Pattern**:
```
https://www2.census.gov/geo/tiger/TIGER{year}/{LEVEL}/tl_{year}_{state}_{level}.zip
```

## Module: acs_parser.py

**Purpose**: Parses ACS DAT files into unified CSV format

**Key Class**: `ACSParser`

**Methods**:
- `load_tiger_levels()` - Loads enabled TIGER levels for filtering
- `should_include_geoid(geoid)` - Filters rows by summary level (first 3 chars of GEO_ID)
- `load_table_shells_from_zip(zip_path)` - Loads metadata from table_shells.txt
- `iterate_dat_files_from_zip(zip_path)` - Yields (filename, content) for each DAT file
- `parse_dat_content(filename, content, table_shells)` - Parses single DAT file
- `_process_dat_row(row_dict, table_shells)` - Processes one row into unified format
- `create_unified_csv_from_zip(zip_path, output_path)` - Main orchestration

**DAT File Format**:
- Pipe-delimited CSV
- First column: GEO_ID
- Remaining columns: {TABLE}_{VARTYPE}{LINE} (e.g., B01001_E001, B01001_M001)
- Variable types: E (estimate), M (margin), EA (annotation), MA, PE (percent estimate), PM, PEA, PMA, SS

**Parsing Algorithm**:
1. Read table_shells.txt to build metadata lookup (Unique ID → Title/Universe/Label)
2. For each DAT file in ZIP:
   - Read as CSV with pipe delimiter
   - For each row:
     - Extract GEO_ID
     - Filter by summary level (drop if not in enabled TIGER levels)
     - For each data column, parse table ID, variable type, and line number
     - Look up metadata using {TABLE}_{LINE} key
     - Accumulate all variable types for same Unique ID
     - Output one row per Unique ID
3. Write to gzipped CSV

**Output CSV Columns**:
```
GEO_ID|Table ID|Unique ID|Line|E|EA|M|MA|PE|PEA|PM|PMA|SS
```

## Module: duckdb_handler.py

**Purpose**: Loads data into DuckDB staging databases

**Key Class**: `DuckDBHandler`

**Constructor Parameters**:
- `database_path` - Base path for staging databases
- `staging_step` - Which pipeline step (load, percentiles, json_summaries)

**Methods**:
- `initialize_database()` - Creates staging database connection with dependencies attached
- `import_acs_data(data_path, year)` - Loads unified CSV using DuckDB's read_csv_auto
- `import_table_metadata()` - Loads table_shells.txt as metadata lookup table
- `create_readable_view(year)` - Creates view joining ACS data with metadata
- `import_tiger_data(data_path, year)` - Loads TIGER shapefiles using ST_Read
- `_import_tiger_zip_file(zip_file, year)` - Imports single TIGER ZIP
- `_parse_tiger_filename(filename)` - Extracts summary level from filename

**SQL Patterns**:
```sql
-- Load CSV
CREATE TABLE acs_unified_{year} AS
SELECT * FROM read_csv_auto('{path}', delim='|')

-- Load shapefile
CREATE TABLE tiger_{level}_{year} AS
SELECT * FROM ST_Read('{shp_file}')

-- Readable view
CREATE VIEW acs_readable_{year} AS
SELECT a.*, m.Title, m.Universe, m.Label
FROM acs_unified_{year} a
INNER JOIN table_metadata m ON a."Unique ID" = m."Unique ID"
```

**Staging Strategy**:
- Uses `StagingDatabaseHandler` to manage separate databases per pipeline step
- Dependencies automatically attached (e.g., percentiles attaches load_db)

## Module: staging_db_handler.py

**Purpose**: Manages staging database lifecycle and dependencies

**Key Class**: `StagingDatabaseHandler`

**Database Steps**:
```python
{
    'load': {
        'dependencies': [],
        'description': 'Initial data load'
    },
    'percentiles': {
        'dependencies': ['load'],
        'description': 'Percentile calculations'
    },
    'json_summaries': {
        'dependencies': ['load', 'percentiles'],
        'description': 'JSON summary generation'
    }
}
```

**Methods**:
- `get_staging_database_path(step)` - Returns path for specific step
- `create_staging_connection(step, attach_dependencies)` - Creates connection with deps attached
- `close_all_connections()` - Closes all open database connections

**File Naming**:
```
{base_path}.staging.{step}.db
```

Example: `census_acs.staging.load.db`

**ATTACH Pattern**:
```sql
ATTACH '{load_db_path}' AS load_db
-- Now can query: load_db.acs_unified_2023
```

## Module: percentile_processor.py

**Purpose**: Calculates percentile rankings using hash-based partitioning

**Key Class**: `PercentileProcessor`

**Constructor Parameters**:
- `connection` - DuckDB connection (with load_db attached)
- `active_summary_levels` - Set of summary level codes to process
- `logger` - Logger instance

**Methods**:
- `_validate_source_data(year, summary_levels_sql)` - Checks for NULL critical fields
- `create_base_geography_view(year)` - Creates view with parsed GEO_ID fields
- `process_partition(partition_id, total_partitions)` - Processes one hash partition
- `combine_partitions(total_partitions, year)` - Combines all partitions into final table
- `create_readable_view(year)` - Creates view with metadata joined
- `cleanup_partitions(total_partitions)` - Removes temporary tables
- `process_percentiles(year, test_mode)` - Main orchestration

**Hash Partitioning Algorithm**:
1. Create base_geography view (parses GEO_ID fields from load_db)
2. For partition_id in 0 to N-1:
   - SELECT * FROM base_geography WHERE hash(UID) % N = partition_id
   - Calculate PERCENT_RANK() OVER (PARTITION BY UID ORDER BY estimate)
   - Calculate state and county percentiles with CASE statements
   - Store in temp_partition_{partition_id} table
3. Combine: CREATE TABLE from temp_partition_0, INSERT from rest
4. Validate: Check for NULL rows in final table
5. Cleanup: DROP all temp partition tables

**Window Function Pattern**:
```sql
CAST(PERCENT_RANK() OVER (
    PARTITION BY UID 
    ORDER BY estimate
) AS FLOAT) as national_percentile,

CAST(CASE 
    WHEN summary_level > '040' THEN
        PERCENT_RANK() OVER (
            PARTITION BY UID, state_fips 
            ORDER BY estimate
        )
    ELSE NULL
END AS FLOAT) as state_percentile
```

**GEO_ID Parsing**:
```sql
SUBSTR(GEO_ID, 1, 3) AS summary_level,
SUBSTR(GEO_ID, 10, 2) AS state_fips,
CASE WHEN SUBSTR(GEO_ID, 1, 3) IN ('050', '140', '150')
    THEN SUBSTR(GEO_ID, 12, 3) 
    ELSE NULL END AS county_fips
```

**Configuration**:
- Memory limit: 20GB (configurable)
- Threads: 16 (configurable)
- Partitions: 96 production, 2 test mode

## Module: json_summary_processor.py

**Purpose**: Creates JSON summaries of ACS data grouped by geography

**Key Class**: `JsonSummaryProcessor`

**Constructor Parameters**:
- `connection` - DuckDB connection (with load_db and percentiles_db attached)
- `logger` - Logger instance

**Methods**:
- `_load_table_filter(table_list_path)` - Loads optional table filter CSV
- `create_base_summary_view(year, table_filter)` - Creates view with filtered tables
- `process_partition(partition_id, total_partitions, year)` - Processes one partition
- `combine_partitions(total_partitions, year)` - Combines partitions
- `cleanup_partitions(total_partitions)` - Cleanup
- `process_json_summaries(year, test_mode, table_list_path)` - Main orchestration

**JSON Aggregation Pattern**:
```sql
SELECT
    GEO_ID,
    Universe,
    Title,
    JSON_OBJECT_AGG(
        Label,
        JSON_OBJECT(
            'estimate', estimate,
            'national_percentile', national_percentile,
            'state_percentile', state_percentile,
            'county_percentile', county_percentile
        )
    ) as labels_data
FROM base_summary
GROUP BY GEO_ID, Universe, Title
```

**Table Filtering**:
- Optional CSV file: `table_id,include`
- Filters which ACS tables included in JSON output
- Enables domain-specific databases (e.g., housing-only, demographics-only)

**Partitioning**:
- Uses hash(GEO_ID, Universe) for distribution
- Same pattern as percentile_processor

## Module: production_db_processor.py

**Purpose**: Creates production databases with normalized schema

**Key Class**: `ProductionDatabaseProcessor`

**Constructor Parameters**:
- `load_connection` - Connection to staging load DB
- `percentiles_connection` - Connection to staging percentiles DB
- `json_connection` - Connection to staging JSON summaries DB
- `*_db_path` - Paths to staging databases (for ATTACH)
- `logger` - Logger instance

**Methods**:
- `create_unified_tiger_table(year)` - Unifies per-level TIGER tables
- `create_percentiles_production_db(year, output_path)` - Creates percentiles DB
- `create_json_summaries_production_db(year, output_path)` - Creates JSON DB

**Unified TIGER Algorithm**:
```sql
CREATE TABLE tiger_geometries AS
SELECT 
    '040' as summary_level,
    GEOID as geo_id,
    NAME as name,
    geom
FROM tiger_state_2023
UNION ALL
SELECT '050', GEOID, NAME, geom FROM tiger_county_2023
UNION ALL
SELECT '140', GEOID, NAME, geom FROM tiger_tract_2023
-- ... etc
```

**Column Normalization**:
- Original: `GEO_ID`, `"Table ID"`, `"Unique ID"`
- Normalized: `geo_id`, `table_id`, `unique_id`
- Pattern: Quoted mixed-case → snake_case

**Index Strategy**:
```sql
-- Percentiles DB
CREATE INDEX idx_metadata_unique_id ON table_metadata(unique_id)
CREATE INDEX idx_tiger_geo_id ON tiger_geometries(geo_id)
CREATE INDEX idx_tiger_geom ON tiger_geometries USING RTREE(geom)

-- JSON Summaries DB
CREATE INDEX idx_summary_geo_universe ON geo_summary_lookup(geo_id, universe)
CREATE INDEX idx_tiger_geo_id ON tiger_geometries(geo_id)
CREATE INDEX idx_tiger_geom ON tiger_geometries USING RTREE(geom)
```

**View Creation**:
```sql
-- Percentiles with geography
CREATE VIEW acs_percentiles_with_geo AS
SELECT p.*, t.name, t.geom
FROM acs_with_percentiles p
LEFT JOIN tiger_geometries t ON p.geo_id = t.geo_id

-- JSON with geography
CREATE VIEW geo_lookup AS
SELECT s.*, t.name, t.geom
FROM geo_summary_lookup s
LEFT JOIN tiger_geometries t ON s.geo_id = t.geo_id
```

## Module: utils.py

**Purpose**: Utility functions for logging and formatting

**Key Functions**:
- `setup_logging(level, log_file, console)` - Configures Python logging and structlog
- `format_file_size(size_bytes)` - Formats bytes as human-readable string (KB, MB, GB, TB)

**Logging Configuration**:
- Uses structlog for structured logging
- Console output: Key-value format with colors
- File output: JSON format
- Integrated with Python standard logging

## Module: config.py

**Purpose**: TIGER level configuration helper

**Key Functions**:
- `get_enabled_tiger_level_codes()` - Reads tiger_levels.toml and returns active summary level codes

**TOML Format**:
```toml
[state]
code = "040"
name = "State"

[county]
code = "050"
name = "County"
```

## Configuration Files

### config/settings.py

Dataclass-based configuration:
- `CensusConfig` - Base URL for Census data
- `DatabaseConfig` - DuckDB settings
- `LoggingConfig` - Log level, file, console
- `TestConfig` - Test mode limits
- `PercentileConfig` - Memory, threads, partitions, temp space

### config/tiger_levels.toml

Active TIGER summary levels:
- Commented entries are disabled
- code field used for filtering
- name field for documentation

### config/table_list.csv

Optional table filter for json-summaries:
```csv
table_id,include
B01001,1
B01002,1
B01003,0
```

## Data Flow

```
DAT files (ZIP) 
  → acs_parser.py → unified CSV 
  → duckdb_handler.py → staging.load.db
  → percentile_processor.py → staging.percentiles.db
  → json_summary_processor.py → staging.json_summaries.db
  → production_db_processor.py → production databases

TIGER shapefiles (ZIP)
  → duckdb_handler.py → staging.load.db (per-level tables)
  → production_db_processor.py → unified tiger_geometries table
```

## Error Handling Patterns

All processor classes raise custom exceptions:
- `PercentileProcessorError`
- `JsonSummaryProcessorError`
- `ProductionDatabaseError`

Validation checks:
- NULL row detection in source data (fail-fast)
- NULL row detection in final output (data corruption)
- Table/file existence checks before processing
- Row count logging at each stage

## Testing

Test mode (`--test-mode` flag):
- Reduces partitions (2 instead of 96)
- Limits rows per file (1000 rows)
- Limits files processed (1 file)
- Faster validation of pipeline changes

