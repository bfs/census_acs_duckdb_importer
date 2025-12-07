"""
Percentile processor for ACS data using hash-based partitioning.

This module processes ACS data to calculate percentiles at national, state, and county levels
using memory-efficient hash-based partitioning to avoid out-of-memory errors.
"""

import logging
import tomllib
from pathlib import Path
from typing import Set
import duckdb
from config.settings import settings


class PercentileProcessorError(Exception):
    """Custom exception for percentile processor errors."""
    pass


class PercentileProcessor:
    """Processes ACS data to calculate percentiles using hash-based partitioning."""
    
    def __init__(self, connection: duckdb.DuckDBPyConnection, active_summary_levels: Set[str], logger: logging.Logger):
        """Initialize the percentile processor.
        
        Args:
            connection: DuckDB connection object
            active_summary_levels: Set of active summary level codes (e.g., {'040', '050', '140', '150', '310', '860'})
            logger: Logger instance
            
        Raises:
            PercentileProcessorError: If required parameters are missing or invalid
        """
        if not connection:
            raise PercentileProcessorError("Database connection is required")
        if not active_summary_levels:
            raise PercentileProcessorError("Active summary levels are required")
        if not logger:
            raise PercentileProcessorError("Logger is required")
            
        self.connection = connection
        self.active_summary_levels = active_summary_levels
        self.logger = logger
        
        self.logger.info(f"Initialized with {len(active_summary_levels)} active summary levels: {sorted(active_summary_levels)}")
    
    def _validate_source_data(self, year: int, summary_levels_sql: str) -> None:
        """Validate source data has no NULL critical fields.
        
        Args:
            year: Census year to process
            summary_levels_sql: SQL-formatted list of summary level codes
            
        Raises:
            PercentileProcessorError: If NULL rows are found in source data
        """
        self.logger.info("Validating source data for NULL critical fields...")
        
        # Check for NULL rows in source that would be included in processing
        null_check_sql = f"""
            SELECT COUNT(*) as null_count
            FROM load_db.acs_unified_{year} a
            INNER JOIN load_db.table_metadata m ON a."Unique ID" = m."Unique ID"
            WHERE SUBSTR(a.GEO_ID, 1, 3) IN ({summary_levels_sql})
            AND (
                a."Unique ID" IS NULL 
                OR a.GEO_ID IS NULL 
                OR a."Table ID" IS NULL 
                OR a.E IS NULL
            )
        """
        
        null_count = self.connection.execute(null_check_sql).fetchone()[0]
        
        if null_count > 0:
            # Get sample of problematic rows for debugging
            sample_sql = f"""
                SELECT 
                    a."Unique ID", a.GEO_ID, a."Table ID", a.E,
                    CASE 
                        WHEN a."Unique ID" IS NULL THEN 'Unique ID'
                        WHEN a.GEO_ID IS NULL THEN 'GEO_ID'
                        WHEN a."Table ID" IS NULL THEN 'Table ID'
                        WHEN a.E IS NULL THEN 'E (estimate)'
                    END as null_field
                FROM load_db.acs_unified_{year} a
                INNER JOIN load_db.table_metadata m ON a."Unique ID" = m."Unique ID"
                WHERE SUBSTR(a.GEO_ID, 1, 3) IN ({summary_levels_sql})
                AND (
                    a."Unique ID" IS NULL 
                    OR a.GEO_ID IS NULL 
                    OR a."Table ID" IS NULL 
                    OR a.E IS NULL
                )
                LIMIT 10
            """
            
            samples = self.connection.execute(sample_sql).fetchall()
            
            raise PercentileProcessorError(
                f"Source data validation failed! Found {null_count} rows with NULL critical fields.\n"
                f"Sample problematic rows:\n{samples}\n\n"
                f"This indicates a data quality issue in the load database that must be fixed upstream.\n"
                f"Inspect: SELECT * FROM load_db.acs_unified_{year} WHERE \"Unique ID\" IS NULL OR GEO_ID IS NULL OR \"Table ID\" IS NULL OR E IS NULL"
            )
        
        self.logger.info(f"✓ Source data validation passed - no NULL critical fields found")
    
    def create_base_geography_view(self, year: int) -> None:
        """Create the base geography view for reuse across partitions.
        
        Args:
            year: Census year to process
            
        Raises:
            PercentileProcessorError: If view creation fails
        """
        self.logger.info("Creating base geography view...")
        
        summary_levels_sql = ','.join(f"'{level}'" for level in self.active_summary_levels)
        
        create_view_sql = f"""
        CREATE OR REPLACE VIEW base_geography AS
        WITH simplified_table AS (
            SELECT 
                a."Unique ID" as UID, 
                a.GEO_ID,
                a."Table ID",
                m.Universe, 
                m.Title, 
                m.Label, 
                a.E as estimate,
                SUBSTR(a.GEO_ID, 1, 3) AS summary_level,
                SUBSTR(a.GEO_ID, 10, 2) AS state_fips,
                CASE
                    WHEN SUBSTR(a.GEO_ID, 1, 3) IN ('050', '140', '150') 
                    THEN SUBSTR(a.GEO_ID, 12, 3) 
                    ELSE NULL
                END AS county_fips,
                CASE
                    WHEN SUBSTR(a.GEO_ID, 1, 3) IN ('140', '150') 
                    THEN SUBSTR(a.GEO_ID, 15, 6) 
                    ELSE NULL
                END AS census_tract_fips,
                CASE
                    WHEN SUBSTR(a.GEO_ID, 1, 3) = '150' 
                    THEN SUBSTR(a.GEO_ID, 21, 1) 
                    ELSE NULL
                END AS block_group_fips
            FROM load_db.acs_unified_{year} a
            INNER JOIN load_db.table_metadata m ON a."Unique ID" = m."Unique ID"
            WHERE a.E IS NOT NULL
            AND SUBSTR(a.GEO_ID, 1, 3) IN ({summary_levels_sql})
        )
        SELECT * FROM simplified_table
        """
        
        try:
            self.connection.execute(create_view_sql)
            self.logger.info("Base geography view created successfully")
        except Exception as e:
            raise PercentileProcessorError(f"Failed to create base geography view: {e}")
    
    def process_partition(self, partition_id: int, total_partitions: int) -> int:
        """Process a single hash partition.
        
        Args:
            partition_id: Current partition ID (0-based)
            total_partitions: Total number of partitions
            
        Returns:
            Number of records processed in this partition
            
        Raises:
            PercentileProcessorError: If partition processing fails
        """
        self.logger.info(f"Processing partition {partition_id + 1}/{total_partitions}...")
        
        partition_sql = f"""
        CREATE OR REPLACE TABLE temp_partition_{partition_id} AS
        WITH partition_data AS (
            SELECT *
            FROM base_geography
            WHERE hash(UID) % {total_partitions} = {partition_id}
        )
        SELECT 
            UID,
            GEO_ID,
            "Table ID",
            estimate,
            summary_level,
            state_fips,
            county_fips,
            census_tract_fips,
            block_group_fips,
            
            -- National percentiles (all records for this UID across all partitions)
            -- Cast to FLOAT for 50% storage savings (4 bytes vs 8 bytes for DOUBLE)
            CAST(PERCENT_RANK() OVER (
                PARTITION BY UID 
                ORDER BY estimate
            ) AS FLOAT) as national_percentile,
            
            -- State percentiles (within state for this UID)
            CAST(CASE 
                WHEN summary_level > '040' THEN
                    PERCENT_RANK() OVER (
                        PARTITION BY UID, state_fips 
                        ORDER BY estimate
                    )
                ELSE NULL
            END AS FLOAT) as state_percentile,
            
            -- County percentiles (within county for this UID, where applicable)
            CAST(CASE 
                 WHEN summary_level > '050' and county_fips IS NOT NULL THEN
                    PERCENT_RANK() OVER (
                        PARTITION BY UID, state_fips, county_fips 
                        ORDER BY estimate
                    )
                ELSE NULL
            END AS FLOAT) as county_percentile
            
        FROM partition_data
        """
        
        try:
            self.connection.execute(partition_sql)
            
            # Get record count
            count_result = self.connection.execute(f"SELECT COUNT(*) FROM temp_partition_{partition_id}").fetchone()
            record_count = count_result[0]
            
            self.logger.info(f"Partition {partition_id + 1} processed: {record_count:,} records")
            return record_count
            
        except Exception as e:
            raise PercentileProcessorError(f"Failed to process partition {partition_id}: {e}")
    
    def combine_partitions(self, total_partitions: int, year: int) -> int:
        """Combine all partition results into the final table.
        
        Args:
            total_partitions: Total number of partitions
            year: Census year
            
        Returns:
            Total number of records in final table
            
        Raises:
            PercentileProcessorError: If combining partitions fails
        """
        self.logger.info("Combining partition results...")
        
        try:
            # Create final table from first partition
            self.connection.execute(f"""
                CREATE OR REPLACE TABLE acs_with_percentiles_{year} AS
                SELECT * FROM temp_partition_0
            """)
            
            # Union all remaining partitions
            for partition_id in range(1, total_partitions):
                self.connection.execute(f"""
                    INSERT INTO acs_with_percentiles_{year}
                    SELECT * FROM temp_partition_{partition_id}
                """)
            
            # Get final record count
            count_result = self.connection.execute(f"SELECT COUNT(*) FROM acs_with_percentiles_{year}").fetchone()
            total_records = count_result[0]
            
            self.logger.info(f"Final table created with {total_records:,} records")
            return total_records
            
        except Exception as e:
            raise PercentileProcessorError(f"Failed to combine partitions: {e}")
    
    def create_readable_view(self, year: int) -> None:
        """Create a human-readable view with metadata joined.
        
        Args:
            year: Census year to process
            
        Raises:
            PercentileProcessorError: If view creation fails
        """
        self.logger.info("Creating human-readable percentiles view...")
        
        view_name = f"acs_percentiles_readable_{year}"
        
        create_view_sql = f"""
        CREATE OR REPLACE VIEW {view_name} AS
        SELECT 
            p.GEO_ID,
            p."Table ID",
            m."Unique ID",
            m.Line,
            m.Title,
            m.Universe,
            m.Label,
            p.estimate,
            p.national_percentile,
            p.state_percentile,
            p.county_percentile,
            p.summary_level,
            p.state_fips,
            p.county_fips,
            p.census_tract_fips,
            p.block_group_fips
        FROM acs_with_percentiles_{year} p
        INNER JOIN load_db.table_metadata m ON p.UID = m."Unique ID"
        """
        
        try:
            self.connection.execute(create_view_sql)
            self.logger.info(f"Created human-readable view: {view_name}")
            self.logger.info(f"Usage: SELECT * FROM {view_name} WHERE \"Table ID\" = 'B01001' AND GEO_ID LIKE '%06001%' LIMIT 10")
        except Exception as e:
            raise PercentileProcessorError(f"Failed to create readable view: {e}")
    
    def cleanup_partitions(self, total_partitions: int) -> None:
        """Clean up temporary partition tables.
        
        Args:
            total_partitions: Total number of partitions to clean up
            
        Raises:
            PercentileProcessorError: If cleanup fails
        """
        self.logger.info("Cleaning up temporary tables...")
        
        try:
            for partition_id in range(total_partitions):
                self.connection.execute(f"DROP TABLE IF EXISTS temp_partition_{partition_id}")
            
            self.connection.execute("DROP VIEW IF EXISTS base_geography")
            self.logger.info("Cleanup completed")
            
        except Exception as e:
            raise PercentileProcessorError(f"Failed during cleanup: {e}")
    
    def process_percentiles(self, year: int, test_mode: bool = False) -> int:
        """Process percentiles for ACS data using hash-based partitioning.
        
        Args:
            year: Census year to process
            test_mode: Whether to run in test mode with fewer partitions
            
        Returns:
            Total number of records processed
            
        Raises:
            PercentileProcessorError: If processing fails
        """
        self.logger.info(f"Starting percentile processing for year {year}")
        if test_mode:
            self.logger.info("Running in test mode with reduced partitions")
        
        # Set memory configuration from settings to prevent segfaults
        self.logger.info(f"Configuring DuckDB: memory_limit={settings.percentiles.memory_limit}, "
                        f"threads={settings.percentiles.threads}, "
                        f"temp_directory_size={settings.percentiles.temp_directory_size}")
        self.connection.execute(f"SET memory_limit='{settings.percentiles.memory_limit}'")
        self.connection.execute(f"SET threads={settings.percentiles.threads}")
        self.connection.execute(f"SET max_temp_directory_size='{settings.percentiles.temp_directory_size}'")
        self.connection.execute("SET preserve_insertion_order=false")
        
        # Get partition count from settings
        total_partitions = settings.percentiles.test_partitions if test_mode else settings.percentiles.production_partitions
        self.logger.info(f"Using {total_partitions} hash partitions")
        
        try:
            # Step 0: Validate source data (fail fast if NULL rows detected)
            summary_levels_sql = ','.join(f"'{level}'" for level in self.active_summary_levels)
            self._validate_source_data(year, summary_levels_sql)
            
            # Step 1: Create base geography view
            self.create_base_geography_view(year)
            
            # Step 2: Process each partition
            for partition_id in range(total_partitions):
                self.process_partition(partition_id, total_partitions)
            
            # Step 3: Combine results
            total_records = self.combine_partitions(total_partitions, year)
            
            # Step 4: Cleanup
            self.cleanup_partitions(total_partitions)
            
            # Step 5: Create human-readable view
            self.create_readable_view(year)
            
            # Step 6: Final validation - check for NULL rows
            null_count = self.connection.execute(f"""
                SELECT COUNT(*) FROM acs_with_percentiles_{year}
                WHERE UID IS NULL OR GEO_ID IS NULL OR "Table ID" IS NULL OR estimate IS NULL
            """).fetchone()[0]
            
            if null_count > 0:
                raise PercentileProcessorError(
                    f"Final validation failed: {null_count} NULL rows detected in output. "
                    f"This indicates data corruption during processing."
                )
            
            self.logger.info("✓ Final validation passed - no NULL rows in output")
            self.logger.info("Percentile processing completed successfully")
            return total_records
            
        except Exception as e:
            # Attempt cleanup on failure
            try:
                self.cleanup_partitions(total_partitions)
            except:
                pass  # Don't mask the original error
            raise PercentileProcessorError(f"Percentile processing failed: {e}")


def load_active_summary_levels() -> Set[str]:
    """Load active summary levels from tiger_levels.toml configuration.
    
    Returns:
        Set of active summary level codes
        
    Raises:
        PercentileProcessorError: If configuration cannot be loaded
    """
    config_path = Path("config/tiger_levels.toml")
    if not config_path.exists():
        raise PercentileProcessorError(f"Tiger levels configuration not found: {config_path}")
        
    try:
        with open(config_path, 'rb') as f:
            config = tomllib.load(f)
        
        # Extract codes from uncommented entries
        active_levels = set()
        for key, value in config.items():
            if isinstance(value, dict) and 'code' in value:
                active_levels.add(value['code'])
                
        if not active_levels:
            raise PercentileProcessorError("No active summary levels found in configuration")
            
        return active_levels
        
    except Exception as e:
        raise PercentileProcessorError(f"Failed to load tiger levels configuration: {e}")


def main():
    """Main function for standalone execution."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Process ACS percentiles")
    parser.add_argument("--year", type=int, default=2023, help="Census year to process")
    parser.add_argument("--database", type=str, default="working/census_acs.db", help="Database file path")
    parser.add_argument("--test-mode", action="store_true", help="Run in test mode")
    
    args = parser.parse_args()
    
    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        force=True
    )
    logger = logging.getLogger(__name__)
    
    try:
        # Load configuration
        active_summary_levels = load_active_summary_levels()
        
        # Connect to database
        conn = duckdb.connect(args.database)
        
        # Process percentiles
        processor = PercentileProcessor(conn, active_summary_levels, logger)
        total_records = processor.process_percentiles(args.year, args.test_mode)
        
        conn.close()
        
        print(f"✅ Percentile processing completed successfully: {total_records:,} records")
        
    except PercentileProcessorError as e:
        print(f"❌ Percentile processing failed: {e}")
        exit(1)
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        exit(1)


if __name__ == "__main__":
    main()