# Project Summary

## Overview

This project processes U.S. Census American Community Survey (ACS) 5-year summary files into queryable DuckDB databases with percentile rankings and spatial query capabilities.

## Key Characteristics

- **Data Source**: Processes ACS 5-year summary files (DAT format) and TIGER geographic boundary shapefiles from Census Bureau
- **Output Format**: Two production DuckDB databases containing percentile-ranked estimates and JSON-formatted summaries
- **Processing Architecture**: Multi-stage pipeline with separate staging databases for load, percentiles, and JSON summary generation
- **Scale**: Processes ~3.2 billion rows of ACS estimates across 6 (default) geographic summary levels (state, county, tract, block group, CBSA, ZIP code)
- **Percentile Calculation**: Computes national, state, and county-level percentile rankings for each ACS estimate using hash-based partitioning
- **Geographic Integration**: Unifies TIGER geometry data across all summary levels into single table with spatial index
- **Table Filtering**: Supports selective processing of ACS tables via CSV configuration file for domain-specific databases
- **Spatial Queries**: Enables point-in-polygon lookups and geographic boundary queries via DuckDB spatial extension
- **Column Normalization**: Production databases use snake_case column names instead of original quoted mixed-case names
- **Resource Management**: Configurable memory limits, thread counts, and disk space allocation for large-scale processing

This project is designed to run on commodity hardware and requires 4-8 hours to complete on a single machine.




