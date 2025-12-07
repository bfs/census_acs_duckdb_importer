# Design Decisions

Records architecture choices made during development, including alternatives considered and rationale for selections.

## Database Architecture

**Topic**: Single database vs separate staging databases

**Options Considered**:
1. Single database with all tables
2. Separate staging databases per pipeline step with ATTACH
3. Separate databases with data export/import between steps

**Chosen Approach**: Separate staging databases per pipeline step (#2)

**Purpose**: Isolates each processing stage in its own database file. Load, percentiles, and JSON summaries each get a database. Dependencies handled via DuckDB ATTACH statements. Allows selective cleanup of intermediate stages while preserving inputs.

## Percentile Computation Strategy

**Topic**: How to calculate percentiles for billions of rows

**Options Considered**:
1. In-memory calculation using DuckDB window functions on full dataset
2. Hash-based partitioning with separate PERCENT_RANK() per partition
3. Approximate percentiles using sampling
4. Pre-aggregation to reduce row count before percentile calculation

**Chosen Approach**: Hash-based partitioning (#2)

**Purpose**: Divides data into N partitions using hash(UID) % N. Each partition processes independently, calculates PERCENT_RANK() window functions, then combines results. Partitions process sequentially to limit memory usage. Default 96 partitions balances memory consumption with processing time.

## Production Database Structure

**Topic**: Schema and organization of final databases

**Options Considered**:
1. Single production database with all tables
2. Two databases: one for percentiles, one for JSON summaries
3. Denormalized structure with all metadata in main tables
4. Highly normalized with many small tables

**Chosen Approach**: Two databases with normalized structure (#2)

**Purpose**: Separates percentiles and JSON summaries into distinct database files. Allows users to download only needed database. Each contains table_metadata and tiger_geometries. Column names normalized to snake_case from original quoted mixed-case.

## Column Name Normalization

**Topic**: Column naming in production databases

**Options Considered**:
1. Keep original Census names (`GEO_ID`, `"Table ID"`, `"Unique ID"`)
2. Normalize to snake_case (geo_id, table_id, unique_id)
3. Use abbreviated names (gid, tid, uid)

**Chosen Approach**: Normalize to snake_case (#2)

**Purpose**: Production databases convert quoted mixed-case columns to snake_case. Staging databases retain original names for traceability to source data. Normalization happens during production database creation.

## TIGER Geometry Handling

**Topic**: Organization of geographic boundary data

**Options Considered**:
1. Separate table per summary level (tiger_state_2023, tiger_county_2023, etc.)
2. Single unified table with summary_level column
3. Separate databases per geographic level

**Chosen Approach**: Separate tables in staging, unified table in production (#1 → #2)

**Purpose**: Staging databases store TIGER data in per-level tables matching download structure. Production databases create unified tiger_geometries table with summary_level column. UNION ALL combines all levels. Single table simplifies joins and queries. Spatial index (RTREE) created on geometry column.

## Table Filtering Mechanism

**Topic**: How to select subset of ACS tables for processing

**Options Considered**:
1. Process all tables always
2. Command-line parameter listing table IDs
3. Configuration file (CSV) with table inclusion flags
4. Separate config files per domain (housing.csv, demographics.csv)

**Chosen Approach**: Optional CSV configuration file (#3)

**Purpose**: config/table_list.csv with columns: table_id, include. If file exists, json-summaries filters tables based on include flag. If file absent, processes all tables. Enables creating domain-specific databases by running json-summaries with different config files.

## GEO_ID Filtering by Summary Level

**Topic**: Which geographic levels to include in processing

**Options Considered**:
1. Process all summary levels in source data
2. Configuration file (TOML) listing enabled levels
3. Command-line parameter specifying levels
4. Auto-detect based on downloaded TIGER files

**Chosen Approach**: TOML configuration file (#2)

**Purpose**: config/tiger_levels.toml defines active summary levels. Parser checks first 3 characters of GEO_ID and drops rows not matching enabled levels. Reduces data volume early in pipeline. Commented entries in TOML are disabled. Code field used for filtering (040, 050, 140, 150, 310, 860).

## Partitioning Hash Function

**Topic**: How to distribute data across partitions

**Options Considered**:
1. Round-robin distribution
2. Hash-based using DuckDB hash() function
3. Range partitioning by geographic code
4. Random sampling into partitions

**Chosen Approach**: Hash-based using hash(UID) % N (#2)

**Purpose**: DuckDB hash() function on UID column provides even distribution. Modulo operation assigns to partition. Same UID always goes to same partition. Ensures all records for a UID processed together for PERCENT_RANK() calculation. N=96 partitions for production, N=2 for test mode.

## JSON Structure for Summaries

**Topic**: Format for summarized ACS data

**Options Considered**:
1. Nested JSON with hierarchy of table → universe → labels
2. Flat JSON with label as key, values as object
3. Array of objects (one per label)
4. CSV with JSON column

**Chosen Approach**: Flat JSON with label as key (#2)

**Purpose**: JSON_OBJECT_AGG groups labels with their values. Each label maps to object containing estimate and percentiles. Structure: {label: {estimate, national_percentile, state_percentile, county_percentile}}. Compact format. Easy to parse in client applications. Stored in labels_data column.

## View Strategy in Production Databases

**Topic**: Which views to create for user convenience

**Options Considered**:
1. No views, users write own queries
2. One view joining all tables
3. Two views: with and without geography
4. Views for common query patterns only

**Chosen Approach**: Two views per database (#3)

**Purpose**: Percentiles database: acs_percentiles_readable (no geography), acs_percentiles_with_geo (with LEFT JOIN to tiger_geometries). JSON database: geo_lookup (joins summaries with geometries). Views hide JOIN complexity. Users can query raw tables for performance or views for convenience.

## Validation and Error Handling

**Topic**: When and how to validate data quality

**Options Considered**:
1. No validation, assume data is clean
2. Validation at end of each stage
3. Fail-fast validation at start of processing
4. Detailed validation with auto-correction

**Chosen Approach**: Fail-fast validation with final check (#3)

**Purpose**: Percentile processor validates source data before processing. Checks for NULL values in critical fields (UID, GEO_ID, Table ID, estimate). Raises error if found with sample of problematic rows. Final validation after processing checks output for NULL rows. Indicates data corruption if detected.

## Staging Database Cleanup

**Topic**: When to delete intermediate databases

**Options Considered**:
1. Auto-delete after each stage completes
2. Manual cleanup via shell commands (rm)
3. Keep all staging databases permanently
4. Delete automatically after production creation

**Chosen Approach**: Manual cleanup via shell commands (#2)

**Purpose**: Staging databases preserved after pipeline completion. Users can delete them manually using standard shell commands (rm, ls). Staging databases can be inspected for debugging. Allows re-running production creation without re-running full pipeline if needed.

## CSV Format for Unified ACS Data

**Topic**: Format for intermediate CSV file

**Options Considered**:
1. CSV with comma delimiter, uncompressed
2. CSV with pipe delimiter, gzip compressed
3. Parquet format
4. Direct database import without intermediate file

**Chosen Approach**: Pipe-delimited CSV with gzip compression (#2)

**Purpose**: Matches Census Bureau DAT file delimiter (pipe). Avoids delimiter conflicts with data values. Gzip compression reduces file size (~20-30GB compressed vs ~100GB uncompressed). DuckDB read_csv_auto handles gzip natively. File stored in output/ directory as acs_unified_{year}.csv.gz.

## TIGER File Processing

**Topic**: How to load shapefiles into database

**Options Considered**:
1. Extract ZIP, load shapefile, delete extracted files
2. DuckDB zip:// protocol to read directly from ZIP
3. Pre-convert to GeoJSON
4. Use external tool (ogr2ogr) for conversion

**Chosen Approach**: Extract to temp, load, cleanup (#1)

**Purpose**: DuckDB spatial extension ST_Read requires file path. Shapefiles in ZIP extracted to temporary directory. ST_Read loads into table. Temp directory deleted after import. DuckDB zip:// protocol doesn't support shapefiles. Temporary extraction necessary but cleaned up immediately.

## Percentile Column Data Type

**Topic**: Precision for percentile values

**Options Considered**:
1. DOUBLE (8 bytes, full precision)
2. FLOAT (4 bytes, reduced precision)
3. DECIMAL fixed precision
4. INTEGER (scaled 0-10000)

**Chosen Approach**: FLOAT (4 bytes) (#2)

**Purpose**: Percentile values cast to FLOAT instead of DOUBLE. Reduces storage by 50% (4 bytes vs 8 bytes per value). Three percentile columns per row means 12 bytes vs 24 bytes. ~3 billion rows means ~36GB savings. Precision sufficient for percentile rankings (0.0 to 1.0 range).

## Production Database Creation Strategy

**Topic**: How to build production databases from staging

**Options Considered**:
1. Export staging data, import into production
2. Copy database file and modify schema
3. Create new database, use ATTACH and INSERT INTO SELECT
4. Views into staging databases

**Chosen Approach**: Create new database with ATTACH (#3)

**Purpose**: Creates empty production database. Uses ATTACH to connect staging databases. INSERT INTO SELECT copies and transforms data. Column renaming via AS clauses. Unified TIGER table created via UNION ALL. Indexes created after data load. Staging databases read-only during process.

