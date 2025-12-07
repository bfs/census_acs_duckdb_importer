"""
JSON summary processor for ACS data using hash-based partitioning.

This module processes ACS percentile data to create nested JSON summaries for each GEO_ID
using memory-efficient hash-based partitioning to avoid out-of-memory errors.
"""

import logging
from typing import Optional, Set
import duckdb
from config.settings import settings


class JsonSummaryProcessorError(Exception):
    """Custom exception for JSON summary processor errors."""
    pass


class JsonSummaryProcessor:
    """Processes ACS percentile data to create JSON summaries using hash-based partitioning."""
    
    def __init__(self, connection: duckdb.DuckDBPyConnection, logger: logging.Logger):
        """Initialize the JSON summary processor.
        
        Args:
            connection: DuckDB connection object
            logger: Logger instance
            
        Raises:
            JsonSummaryProcessorError: If required parameters are missing or invalid
        """
        if not connection:
            raise JsonSummaryProcessorError("Database connection is required")
        if not logger:
            raise JsonSummaryProcessorError("Logger is required")
            
        self.connection = connection
        self.logger = logger
        
        self.logger.info("Initialized JSON summary processor")
    
    def load_table_list_filter(self, table_list_path: str = "config/table_list.csv") -> None:
        """Load table_list.csv as a temporary table for filtering.
        
        This is loaded dynamically during JSON summaries generation to allow
        creating multiple different production databases from the same
        load/percentiles databases.
        
        Args:
            table_list_path: Path to the table_list.csv file
            
        Raises:
            JsonSummaryProcessorError: If loading fails
        """
        self.logger.info(f"Loading table list filter from {table_list_path}...")
        
        try:
            # Load table_list.csv as a temporary table in this database
            self.connection.execute("DROP TABLE IF EXISTS table_list_filter")
            self.connection.execute(f"""
                CREATE TEMP TABLE table_list_filter AS
                SELECT * FROM read_csv_auto('{table_list_path}')
            """)
            
            # Get count of tables marked for inclusion
            include_result = self.connection.execute(
                "SELECT COUNT(*) FROM table_list_filter WHERE \"Include in Summary\" = 1"
            ).fetchone()
            include_count = include_result[0] if include_result else 0
            
            self.logger.info(f"Loaded table list filter: {include_count} tables marked for inclusion")
            
        except Exception as e:
            raise JsonSummaryProcessorError(f"Failed to load table list filter: {e}")
    
    def create_base_data_view(self, year: int, filter_enabled: bool = True) -> None:
        """Create the base data view for reuse across partitions.
        
        Filters data to only include tables marked with "Include in Summary" = 1 
        in the table_list configuration (if filter is enabled).
        
        Args:
            year: Census year to process
            filter_enabled: Whether to apply table_list filtering
            
        Raises:
            JsonSummaryProcessorError: If view creation fails
        """
        if filter_enabled:
            self.logger.info("Creating base data view with table_list filtering...")
            create_view_sql = f"""
            CREATE OR REPLACE VIEW base_json_data AS
            SELECT 
                p.GEO_ID,
                m.Universe,
                m.Title,
                m.Label,
                p.estimate,
                p.national_percentile,
                p.state_percentile,
                p.county_percentile
            FROM percentiles_db.acs_with_percentiles_{year} p
            INNER JOIN load_db.table_metadata m ON p.UID = m."Unique ID"
            INNER JOIN table_list_filter tl 
                ON p."Table ID" = tl."Table ID"
            WHERE tl."Include in Summary" = 1
            """
        else:
            self.logger.info("Creating base data view WITHOUT filtering (all tables)...")
            create_view_sql = f"""
            CREATE OR REPLACE VIEW base_json_data AS
            SELECT 
                p.GEO_ID,
                m.Universe,
                m.Title,
                m.Label,
                p.estimate,
                p.national_percentile,
                p.state_percentile,
                p.county_percentile
            FROM percentiles_db.acs_with_percentiles_{year} p
            INNER JOIN load_db.table_metadata m ON p.UID = m."Unique ID"
            """
        
        try:
            self.connection.execute(create_view_sql)
            
            # Log how many records passed the filter
            count_result = self.connection.execute("SELECT COUNT(*) FROM base_json_data").fetchone()
            filtered_count = count_result[0] if count_result else 0
            
            self.logger.info(f"Base data view created successfully with {filtered_count:,} records")
        except Exception as e:
            raise JsonSummaryProcessorError(f"Failed to create base data view: {e}")
    
    def process_partition(self, partition_id: int, total_partitions: int) -> int:
        """Process a single hash partition to create JSON summaries.
        
        Args:
            partition_id: Current partition ID (0-based)
            total_partitions: Total number of partitions
            
        Returns:
            Number of GEO_IDs processed in this partition
            
        Raises:
            JsonSummaryProcessorError: If partition processing fails
        """
        self.logger.info(f"Processing JSON partition {partition_id + 1}/{total_partitions}...")
        
        partition_sql = f"""
        CREATE TABLE temp_json_partition_{partition_id} AS
        WITH partition_data AS (
            SELECT *
            FROM base_json_data
            WHERE hash(GEO_ID) % {total_partitions} = {partition_id}
        ),
        
        -- Create records with Universe, Title as separate fields and Label-nested JSON
        label_grouped AS (
            SELECT 
                GEO_ID,
                Universe,
                Title,
                JSON_GROUP_OBJECT(
                    Label,
                    JSON_OBJECT(
                        'estimate', estimate,
                        'national_percentile', CAST(ROUND(national_percentile * 100, 2) AS DECIMAL(5,2)),
                        'state_percentile', CAST(ROUND(state_percentile * 100, 2) AS DECIMAL(5,2)),
                        'county_percentile', CAST(ROUND(county_percentile * 100, 2) AS DECIMAL(5,2))
                    )
                ) as labels_data
            FROM partition_data
            GROUP BY GEO_ID, Universe, Title
        )
        
        SELECT 
            GEO_ID,
            Universe,
            Title,
            labels_data
        FROM label_grouped
        """
        
        try:
            self.connection.execute(partition_sql)
            
            # Get record count (now GEO_ID + Universe + Title combinations)
            count_result = self.connection.execute(f"SELECT COUNT(*) FROM temp_json_partition_{partition_id}").fetchone()
            record_count = count_result[0]
            
            self.logger.info(f"JSON partition {partition_id + 1} processed: {record_count:,} records")
            return record_count
            
        except Exception as e:
            raise JsonSummaryProcessorError(f"Failed to process JSON partition {partition_id}: {e}")
    
    def combine_partitions(self, total_partitions: int, year: int) -> int:
        """Combine all partition results into the final lookup table.
        
        Args:
            total_partitions: Total number of partitions
            year: Census year
            
        Returns:
            Total number of GEO_IDs in final table
            
        Raises:
            JsonSummaryProcessorError: If combining partitions fails
        """
        self.logger.info("Combining JSON partition results...")
        
        try:
            # Create final table from first partition
            self.connection.execute(f"""
                CREATE OR REPLACE TABLE geo_summary_lookup_{year} AS
                SELECT * FROM temp_json_partition_0
            """)
            
            # Union all remaining partitions
            for partition_id in range(1, total_partitions):
                self.connection.execute(f"""
                    INSERT INTO geo_summary_lookup_{year}
                    SELECT * FROM temp_json_partition_{partition_id}
                """)
            
            # Create indexes for fast lookups
            self.connection.execute(f"""
                CREATE INDEX idx_geo_summary_lookup_{year}_geo_id 
                ON geo_summary_lookup_{year}(GEO_ID)
            """)
            self.connection.execute(f"""
                CREATE INDEX idx_geo_summary_lookup_{year}_universe 
                ON geo_summary_lookup_{year}(Universe)
            """)
            self.connection.execute(f"""
                CREATE INDEX idx_geo_summary_lookup_{year}_title 
                ON geo_summary_lookup_{year}(Title)
            """)
            
            # Get final record count
            count_result = self.connection.execute(f"SELECT COUNT(*) FROM geo_summary_lookup_{year}").fetchone()
            total_records = count_result[0]
            
            self.logger.info(f"Final lookup table created with {total_records:,} records")
            return total_records
            
        except Exception as e:
            raise JsonSummaryProcessorError(f"Failed to combine JSON partitions: {e}")
    
    def cleanup_partitions(self, total_partitions: int) -> None:
        """Clean up temporary partition tables.
        
        Args:
            total_partitions: Total number of partitions to clean up
            
        Raises:
            JsonSummaryProcessorError: If cleanup fails
        """
        self.logger.info("Cleaning up temporary JSON tables...")
        
        try:
            for partition_id in range(total_partitions):
                self.connection.execute(f"DROP TABLE IF EXISTS temp_json_partition_{partition_id}")
            
            self.connection.execute("DROP VIEW IF EXISTS base_json_data")
            self.logger.info("JSON cleanup completed")
            
        except Exception as e:
            raise JsonSummaryProcessorError(f"Failed during JSON cleanup: {e}")
    
    def process_json_summaries(self, year: int, test_mode: bool = False, table_list_path: Optional[str] = None) -> int:
        """Process JSON summaries for all GEO_IDs using hash-based partitioning.
        
        Args:
            year: Census year to process
            test_mode: Whether to run in test mode with fewer partitions
            table_list_path: Path to table_list.csv filter file
            
        Returns:
            Total number of GEO_IDs processed
            
        Raises:
            JsonSummaryProcessorError: If processing fails
        """
        self.logger.info(f"Starting JSON summary processing for year {year}")
        if test_mode:
            self.logger.info("Running in test mode with reduced partitions")
        
        # Set memory configuration from settings
        # Remove memory_limit - let DuckDB manage memory dynamically
        self.connection.execute(f"SET max_temp_directory_size='{settings.percentiles.temp_directory_size}'")
        self.connection.execute("SET preserve_insertion_order=false")
        
        # Get partition count from settings
        total_partitions = settings.percentiles.test_partitions if test_mode else settings.percentiles.production_partitions
        self.logger.info(f"Using {total_partitions} hash partitions for JSON processing")
        
        try:
            # Step 1: Load table list filter dynamically (if provided)
            filter_enabled = table_list_path is not None
            if filter_enabled:
                self.load_table_list_filter(table_list_path)
            else:
                self.logger.info("No table list filter provided - processing all tables")
            
            # Step 2: Create base data view
            self.create_base_data_view(year, filter_enabled)
            
            # Step 3: Process each partition
            for partition_id in range(total_partitions):
                self.process_partition(partition_id, total_partitions)
            
            # Step 4: Combine results
            total_geo_ids = self.combine_partitions(total_partitions, year)
            
            # Step 5: Cleanup
            self.cleanup_partitions(total_partitions)
            
            self.logger.info("JSON summary processing completed successfully")
            return total_geo_ids
            
        except Exception as e:
            # Attempt cleanup on failure
            try:
                self.cleanup_partitions(total_partitions)
            except:
                pass  # Don't mask the original error
            raise JsonSummaryProcessorError(f"JSON summary processing failed: {e}")


def main():
    """Main function for standalone execution."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Process ACS JSON summaries")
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
        # Connect to database
        conn = duckdb.connect(args.database)
        
        # Process JSON summaries
        processor = JsonSummaryProcessor(conn, logger)
        total_geo_ids = processor.process_json_summaries(args.year, args.test_mode)
        
        conn.close()
        
        print(f"✅ JSON summary processing completed successfully: {total_geo_ids:,} GEO_IDs")
        
    except JsonSummaryProcessorError as e:
        print(f"❌ JSON summary processing failed: {e}")
        exit(1)
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        exit(1)


if __name__ == "__main__":
    main()
