# ACS and TIGER Data Format Reference

Background information on Census Bureau data formats processed by this tool.

## ACS 5-Year Summary File Format

### DAT File Structure

ACS summary files consist of multiple DAT files in pipe-delimited format. Each DAT file contains:

**Column 1**: `GEO_ID` - Census geographic identifier

**Remaining Columns**: Data columns following naming pattern `{TABLE_ID}_{VARIABLE_TYPE}{LINE}`

Example column names:
- `B01001_E001` - Table B01001, Estimate, Line 001
- `B01001_M001` - Table B01001, Margin of Error, Line 001
- `B19013_E001` - Table B19013, Estimate, Line 001

### Column Naming Pattern

```
<TABLE_ID>_<VARIABLE_TYPE><LINE>
```

- **TABLE_ID**: ACS table identifier (e.g., B01001, B19013, C17002)
- **VARIABLE_TYPE**: 1-2 character code for data type (see Variable Types table)
- **LINE**: 3-digit zero-padded line number (001, 002, 003, etc.)

### Variable Types

| Code | Name | Availability | Description |
|------|------|--------------|-------------|
| E | Estimate | Detailed Tables, Subject Tables, Data Profiles, Comparison Profiles | Numeric representation of the estimate |
| EA | Estimate Annotation | Detailed Tables, Subject Tables, Data Profiles, Comparison Profiles | Character representation of the estimate. Use this value in place of E if present |
| M | Margin of Error | Detailed Tables, Subject Tables, Data Profiles | Numeric representation of the margin of error |
| MA | Margin of Error Annotation | Detailed Tables, Subject Tables, Data Profiles | Character representation of the margin of error. Use this in place of M if present |
| PE | Percent Estimate | Data Profiles Only | Numeric estimate represented as a percent |
| PEA | Percent Estimate Annotation | Data Profiles Only | Character estimate represented as a percent. Use this in place of PE if present |
| PM | Percent Margin of Error | Data Profiles Only | Numeric Margin of Error for the corresponding Percent Estimate |
| PMA | Percent Margin of Error Annotation | Data Profiles Only | Character Margin of Error for the corresponding Percent Estimate. Use this in place of PM if present |
| SS | Statistical Significance | Comparison Profiles Only | Returns '*' or 'c' representing statistical significance for the corresponding estimate |

### Table Metadata: table_shells.txt

Metadata file included in ACS data ZIP with pipe-delimited format containing:

- **Table ID**: ACS table identifier
- **Line**: Line number within table (matches LINE in column names)
- **Unique ID**: Composite identifier `{TABLE_ID}_{LINE}` (e.g., B01001_001)
- **Label**: Description of this data point (e.g., "Male:", "Female:", "Under 5 years")
- **Title**: Table title (e.g., "Sex by Age")
- **Universe**: Population universe for table (e.g., "Total population")

### Geography Metadata: geography.txt

Contains geographic information for each GEO_ID:

- Geographic names and descriptions
- Geographic hierarchy relationships
- Geographic codes and identifiers

### GEO_ID Structure

GEO_IDs encode geographic level and location in fixed positions:

```
Positions 1-3:   Summary Level Code (e.g., 040=State, 050=County)
Positions 10-11: State FIPS code
Positions 12-14: County FIPS code (for county-level and below)
Positions 15-20: Census Tract code (for tract-level and below)
Positions 21:    Block Group code (for block group level)
```

Example GEO_IDs:
- `04000US06` - State of California (summary level 040)
- `05000US06001` - Alameda County, CA (summary level 050)
- `14000US06001400100` - Census Tract 4001 in Alameda County (summary level 140)

## TIGER Geographic Boundary Files

### Shapefile Format

TIGER (Topologically Integrated Geographic Encoding and Referencing) files contain geographic boundary data in Esri Shapefile format. Each ZIP archive contains:

- `.shp` - Geometry data
- `.shx` - Shape index
- `.dbf` - Attribute data
- `.prj` - Projection information
- `.xml` - Metadata

### TIGER Summary Levels

| Code | Name | Description | Files |
|------|------|-------------|-------|
| 040 | State | State boundaries | tl_{year}_us_state.zip (national) |
| 050 | County | County boundaries | tl_{year}_us_county.zip (national) |
| 140 | Census Tract | Census tract boundaries | tl_{year}_{state}_tract.zip (per state) |
| 150 | Block Group | Block group boundaries | tl_{year}_{state}_bg.zip (per state) |
| 310 | CBSA | Core Based Statistical Area | tl_{year}_us_cbsa.zip (national) |
| 860 | ZIP Code | ZIP Code Tabulation Area | tl_{year}_us_zcta520.zip (national) |

### File Naming Conventions

**National files**: `tl_{year}_us_{level}.zip`
- Example: `tl_2023_us_state.zip`, `tl_2023_us_county.zip`

**State-specific files**: `tl_{year}_{statefips}_{level}.zip`
- Example: `tl_2023_06_tract.zip` (California tracts)
- Example: `tl_2023_06_bg.zip` (California block groups)

### Key Shapefile Columns

- **GEOID**: Geographic identifier matching ACS GEO_ID format
- **NAME**: Geographic name (e.g., county name, tract number)
- **ALAND**: Land area in square meters
- **AWATER**: Water area in square meters
- **INTPTLAT**: Internal point latitude
- **INTPTLON**: Internal point longitude
- **geom**: Geometry (polygon) data

## Data Download Locations

### ACS Summary Files

Base URL: `https://www2.census.gov/programs-surveys/acs/summary_file/`

Pattern: `{year}/data/5_year_by_state/All_Geographies_Not_Tracts_Block_Groups.zip`

File contains:
- Multiple DAT files (one per table group)
- table_shells.txt
- geography.txt

### TIGER Files

Base URL: `https://www2.census.gov/geo/tiger/`

Pattern: `TIGER{year}/{LEVEL}/`

Examples:
- States: `TIGER2023/STATE/tl_2023_us_state.zip`
- Counties: `TIGER2023/COUNTY/tl_2023_us_county.zip`
- Tracts (CA): `TIGER2023/TRACT/tl_2023_06_tract.zip`

## Unified CSV Format

This tool transforms the ACS DAT files into a unified CSV format:

### Output Structure

```
GEO_ID|Table ID|Unique ID|Line|E|EA|M|MA|PE|PEA|PM|PMA|SS
```

### Transformation Process

1. Load table_shells.txt into lookup dictionary keyed by Unique ID
2. For each DAT file:
   - For each row:
     - Extract GEO_ID
     - Parse each data column name: split `{TABLE_ID}_{VARTYPE}{LINE}` 
     - Look up metadata using `{TABLE_ID}_{LINE}` as key
     - Create output row with GEO_ID, identifiers, and all variable type columns
     - Not all variable type columns will have values for every row
3. Output single gzipped CSV file

### Example Transformation

**Input DAT row**:
```
04000US06|15234|25123|...|B01001_E001|B01001_M001|B01001_E002|...
```

**Parsed column**: `B01001_E001`
- TABLE_ID: `B01001`
- VARIABLE_TYPE: `E`
- LINE: `001`
- Lookup key: `B01001_001`

**Output CSV row**:
```
04000US06|B01001|B01001_001|1|15234||25123||||||
```
(Contains estimate and margin, other variable types empty)

## Data Volume

Typical dataset sizes:

- **ACS ZIP file**: 5-10 GB
- **Unified CSV (compressed)**: 20-30 GB
- **Unified CSV (uncompressed)**: ~100 GB
- **TIGER files (all levels)**: 5-10 GB
- **Final databases**: 200-300 GB combined

Row counts for ACS 2023:
- ~3.2 billion estimate rows after filtering to enabled summary levels
- Covers 6 geographic levels (state, county, tract, block group, CBSA, ZIP)
- ~500 DAT files
- ~30,000 unique data elements (table + line combinations)

## Data Quality Notes

### Null Values

Some ACS estimates are NULL or suppressed for:
- Insufficient sample size
- Data privacy protection
- Geographic areas with zero population

### Annotations

Annotation fields (EA, MA, etc.) contain character codes when special handling needed:
- `**` - Not available
- `***` - Suppressed
- `N` - Not applicable
- Other codes - See ACS documentation

### Statistical Significance

SS field in comparison profiles indicates whether differences between time periods are statistically significant:
- `*` - Statistically significant at 90% confidence level
- `c` - Changed data collection methodology
- Empty - Not statistically significant

## References

- [ACS Summary File Documentation](https://www.census.gov/programs-surveys/acs/technical-documentation/summary-file-documentation.html)
- [TIGER/Line Shapefiles](https://www.census.gov/geographies/mapping-files/time-series/geo/tiger-line-file.html)
- [Geographic Entities and Concepts](https://www.census.gov/programs-surveys/geography/about/glossary.html)





