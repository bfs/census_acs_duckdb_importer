"""
Production database processor for creating optimized, deployment-ready databases.

This module creates compact production databases from staging data with:
- Unified TIGER geometries across all summary levels
- Normalized column names (snake_case)
- Optimized indexes for query patterns
- Views that hide JOIN complexity
"""

import logging
from pathlib import Path
from typing import Optional, List
import duckdb

from config.settings import settings


class ProductionDatabaseError(Exception):
    """Custom exception for production database processor errors."""
    pass


class ProductionDatabaseProcessor:
    """Processes staging databases to create optimized production databases."""
    
    def __init__(self, load_connection: duckdb.DuckDBPyConnection, 
                 percentiles_connection: duckdb.DuckDBPyConnection,
                 json_connection: duckdb.DuckDBPyConnection,
                 load_db_path: str,
                 percentiles_db_path: str,
                 json_db_path: str,
                 logger: logging.Logger):
        """Initialize the production database processor.
        
        Args:
            load_connection: Connection to load staging database
            percentiles_connection: Connection to percentiles staging database
            json_connection: Connection to json_summaries staging database
            load_db_path: Path to load staging database file
            percentiles_db_path: Path to percentiles staging database file
            json_db_path: Path to json_summaries staging database file
            logger: Logger instance
            
        Raises:
            ProductionDatabaseError: If required parameters are missing
        """
        if not all([load_connection, percentiles_connection, json_connection, logger]):
            raise ProductionDatabaseError("All connections and logger are required")
            
        self.load_conn = load_connection
        self.percentiles_conn = percentiles_connection
        self.json_conn = json_connection
        self.load_db_path = load_db_path
        self.percentiles_db_path = percentiles_db_path
        self.json_db_path = json_db_path
        self.logger = logger
        
        self.logger.info("Initialized production database processor")
    
    def get_tiger_tables(self, year: int) -> List[str]:
        """Get list of all TIGER tables for the given year.
        
        Args:
            year: Census year
            
        Returns:
            List of TIGER table names
        """
        result = self.load_conn.execute(f"""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_name LIKE 'tiger_%_{year}'
            ORDER BY table_name
        """).fetchall()
        
        tables = [row[0] for row in result]
        self.logger.info(f"Found {len(tables)} TIGER tables for year {year}")
        return tables
    
    def create_unified_tiger_table(self, year: int) -> int:
        """Create unified TIGER geometries table with normalized column names.
        
        Unions all tiger_*_{year} tables into a single table with consistent schema.
        Normalizes column names to snake_case and standardizes geo_id.
        
        Args:
            year: Census year
            
        Returns:
            Total number of records in unified table
            
        Raises:
            ProductionDatabaseError: If table creation fails
        """
        self.logger.info(f"Creating unified TIGER geometries table for year {year}")
        
        try:
            # Get all TIGER tables
            tiger_tables = self.get_tiger_tables(year)
            
            if not tiger_tables:
                raise ProductionDatabaseError(f"No TIGER tables found for year {year}")
            
            # Build UNION ALL query with normalized columns
            # Different TIGER tables have different schemas - handle varying column names
            union_parts = []
            for table in tiger_tables:
                # Get columns for this table to determine which columns to use
                columns_query = f"""
                    SELECT column_name 
                    FROM information_schema.columns 
                    WHERE table_name = '{table}'
                """
                columns = [row[0] for row in self.load_conn.execute(columns_query).fetchall()]
                
                # Find GEOIDFQ column (may have year suffix like GEOIDFQ20)
                geoidfq_column = None
                for col in columns:
                    if col.startswith('GEOIDFQ'):
                        geoidfq_column = f'"{col}"'
                        break
                
                if not geoidfq_column:
                    self.logger.warning(f"No GEOIDFQ column found in {table}, skipping")
                    continue
                
                # Find NAME column (may have year suffix like NAME20, or NAMELSAD/NAMELSAD20)
                name_column = None
                for col in columns:
                    if col.startswith('NAME') and not col.startswith('NAMELSAD'):
                        name_column = f'"{col}"'
                        break
                
                if not name_column:
                    # Try NAMELSAD
                    for col in columns:
                        if col.startswith('NAMELSAD'):
                            name_column = f'"{col}"'
                            break
                
                if not name_column:
                    name_column = "'Unknown'"  # Default if not found
                
                # Find ALAND column (may have year suffix)
                aland_column = None
                for col in columns:
                    if col.startswith('ALAND'):
                        aland_column = f'"{col}"'
                        break
                
                if not aland_column:
                    aland_column = '0'  # Default to 0 if not found
                
                union_parts.append(f"""
                    SELECT 
                        {geoidfq_column} as geo_id,
                        {name_column} as name,
                        geom,
                        {aland_column} as aland
                    FROM {table}
                """)
            
            union_query = "\nUNION ALL\n".join(union_parts)
            
            # Create unified table
            self.logger.info("Creating tiger_geometries table...")
            self.load_conn.execute("DROP TABLE IF EXISTS tiger_geometries")
            
            create_table_sql = f"""
                CREATE TABLE tiger_geometries AS
                {union_query}
            """
            self.load_conn.execute(create_table_sql)
            
            # Create indexes
            self.logger.info("Creating spatial index on tiger_geometries...")
            self.load_conn.execute("""
                CREATE INDEX idx_tiger_geom ON tiger_geometries USING RTREE (geom)
            """)
            
            self.logger.info("Creating B-tree index on geo_id...")
            self.load_conn.execute("""
                CREATE INDEX idx_tiger_geo_id ON tiger_geometries(geo_id)
            """)
            
            # Get record count
            count_result = self.load_conn.execute("""
                SELECT COUNT(*) FROM tiger_geometries
            """).fetchone()
            record_count = count_result[0] if count_result else 0
            
            self.logger.info(f"Created tiger_geometries with {record_count:,} records")
            return record_count
            
        except Exception as e:
            raise ProductionDatabaseError(f"Failed to create unified TIGER table: {e}")
    
    def create_percentiles_production_db(self, year: int, output_path: Path, create_percentiles_indexes: bool = False) -> None:
        """Create production percentiles database with normalized columns and views.
        
        Args:
            year: Census year
            output_path: Path for production database file
            create_percentiles_indexes: Whether to create indexes on acs_with_percentiles table (default: False due to size)
            
        Raises:
            ProductionDatabaseError: If database creation fails
        """
        self.logger.info(f"Creating production percentiles database: {output_path}")
        
        try:
            # Create new database connection
            prod_conn = duckdb.connect(str(output_path))
            
            # Configure DuckDB for large operations
            prod_conn.execute("SET temp_directory='/tmp/duckdb_temp'")
            prod_conn.execute("SET max_temp_directory_size='300GiB'")
            prod_conn.execute("SET preserve_insertion_order=false")
            
            # Enable spatial extensions
            prod_conn.execute("INSTALL spatial")
            prod_conn.execute("LOAD spatial")
            
            # Attach percentiles and load databases FIRST
            self.logger.info(f"Attaching percentiles database: {self.percentiles_db_path}")
            self.logger.info(f"Attaching load database: {self.load_db_path}")
            
            prod_conn.execute(f"ATTACH '{self.percentiles_db_path}' AS percentiles_db")
            prod_conn.execute(f"ATTACH '{self.load_db_path}' AS load_db")
            
            # Create single acs_with_percentiles table
            # Note: If there are NULL/empty summary_level rows, fix upstream in percentile processing
            self.logger.info("Creating acs_with_percentiles table...")
            prod_conn.execute(f"""
                CREATE TABLE acs_with_percentiles AS
                SELECT 
                    UID as uid,
                    GEO_ID as geo_id,
                    "Table ID" as table_id,
                    estimate,
                    summary_level,
                    state_fips,
                    county_fips,
                    census_tract_fips,
                    block_group_fips,
                    national_percentile,
                    state_percentile,
                    county_percentile
                FROM percentiles_db.acs_with_percentiles_{year}
            """)
            
            # Get row count
            count_result = prod_conn.execute("SELECT COUNT(*) FROM acs_with_percentiles").fetchone()
            row_count = count_result[0] if count_result else 0
            self.logger.info(f"  acs_with_percentiles: {row_count:,} rows")
            
            # Copy metadata table with normalized columns
            self.logger.info("Copying table_metadata with normalized columns...")
            prod_conn.execute("""
                CREATE TABLE table_metadata AS
                SELECT
                    "Table ID" as table_id,
                    "Unique ID" as unique_id,
                    Line as line,
                    Label as label,
                    Title as title,
                    Universe as universe
                FROM load_db.table_metadata
            """)
            
            # Copy tiger_geometries
            self.logger.info("Copying tiger_geometries...")
            prod_conn.execute("""
                CREATE TABLE tiger_geometries AS
                SELECT * FROM load_db.tiger_geometries
            """)
            
            # Detach staging databases to free memory
            self.logger.info("Detaching staging databases...")
            prod_conn.execute("DETACH percentiles_db")
            prod_conn.execute("DETACH load_db")
            
            # Optionally create indexes on acs_with_percentiles (disabled by default due to size)
            if create_percentiles_indexes:
                self.logger.info("Creating indexes on acs_with_percentiles (this may take a while)...")
                self.logger.info("  - Creating index on uid...")
                prod_conn.execute("CREATE INDEX idx_percentiles_uid ON acs_with_percentiles(uid)")
                self.logger.info("  - Creating index on geo_id...")
                prod_conn.execute("CREATE INDEX idx_percentiles_geo_id ON acs_with_percentiles(geo_id)")
                self.logger.info("  - Creating index on table_id...")
                prod_conn.execute("CREATE INDEX idx_percentiles_table_id ON acs_with_percentiles(table_id)")
                self.logger.info("  ✓ Percentiles indexes created")
            else:
                self.logger.info("Skipping indexes on acs_with_percentiles (disabled by default due to table size)")
            
            # Create indexes on smaller tables
            self.logger.info("Creating indexes on metadata and geometry tables...")
            
            self.logger.info("  - Creating index on table_metadata(unique_id)...")
            prod_conn.execute("CREATE INDEX idx_metadata_unique_id ON table_metadata(unique_id)")
            
            self.logger.info("  - Creating index on tiger_geometries(geo_id)...")
            prod_conn.execute("CREATE INDEX idx_tiger_geo_id ON tiger_geometries(geo_id)")
            
            self.logger.info("  - Creating spatial index on tiger_geometries...")
            prod_conn.execute("CREATE INDEX idx_tiger_geom ON tiger_geometries USING RTREE(geom)")
            
            self.logger.info("✅ All indexes created successfully")
            
            # Create views
            self.logger.info("Creating acs_percentiles_readable view...")
            prod_conn.execute("""
                CREATE VIEW acs_percentiles_readable AS
                SELECT 
                    p.geo_id,
                    p.table_id,
                    m.unique_id,
                    m.title,
                    m.universe,
                    m.label,
                    p.estimate,
                    p.national_percentile,
                    p.state_percentile,
                    p.county_percentile
                FROM acs_with_percentiles p
                INNER JOIN table_metadata m ON p.uid = m.unique_id
            """)
            
            self.logger.info("Creating acs_percentiles_with_geo view...")
            prod_conn.execute("""
                CREATE VIEW acs_percentiles_with_geo AS
                SELECT 
                    p.*,
                    t.name as geo_name,
                    t.geom,
                    t.aland
                FROM acs_percentiles_readable p
                LEFT JOIN tiger_geometries t ON p.geo_id = t.geo_id
            """)
            
            # Get record counts
            percentiles_count = prod_conn.execute("SELECT COUNT(*) FROM acs_with_percentiles").fetchone()[0]
            metadata_count = prod_conn.execute("SELECT COUNT(*) FROM table_metadata").fetchone()[0]
            tiger_count = prod_conn.execute("SELECT COUNT(*) FROM tiger_geometries").fetchone()[0]
            
            self.logger.info(f"Production percentiles database created:")
            self.logger.info(f"  - acs_with_percentiles: {percentiles_count:,} records")
            if create_percentiles_indexes:
                self.logger.info(f"    (with indexes on uid, geo_id, table_id)")
            else:
                self.logger.info(f"    (no indexes - querying will use sequential scans)")
            self.logger.info(f"  - table_metadata: {metadata_count:,} records (indexed)")
            self.logger.info(f"  - tiger_geometries: {tiger_count:,} records (indexed)")
            self.logger.info(f"  - Views: acs_percentiles_readable, acs_percentiles_with_geo")
            
            prod_conn.close()
            
        except Exception as e:
            raise ProductionDatabaseError(f"Failed to create production percentiles database: {e}")
    
    def create_json_summaries_production_db(self, year: int, output_path: Path) -> None:
        """Create production JSON summaries database with geo lookup view.
        
        Args:
            year: Census year
            output_path: Path for production database file
            
        Raises:
            ProductionDatabaseError: If database creation fails
        """
        self.logger.info(f"Creating production JSON summaries database: {output_path}")
        
        try:
            # Create new database connection
            prod_conn = duckdb.connect(str(output_path))
            
            # Configure DuckDB for large operations
            prod_conn.execute("SET temp_directory='/tmp/duckdb_temp'")
            prod_conn.execute("SET max_temp_directory_size='300GiB'")
            prod_conn.execute("SET preserve_insertion_order=false")
            
            # Enable spatial extensions
            prod_conn.execute("INSTALL spatial")
            prod_conn.execute("LOAD spatial")
            
            # Attach json_summaries and load databases
            self.logger.info(f"Attaching JSON summaries database: {self.json_db_path}")
            self.logger.info(f"Attaching load database: {self.load_db_path}")
            
            prod_conn.execute(f"ATTACH '{self.json_db_path}' AS json_summaries_db")
            prod_conn.execute(f"ATTACH '{self.load_db_path}' AS load_db")
            
            # Copy geo_summary_lookup with normalized columns
            self.logger.info("Copying geo_summary_lookup with normalized columns...")
            prod_conn.execute(f"""
                CREATE TABLE geo_summary_lookup AS
                SELECT
                    GEO_ID as geo_id,
                    Universe as universe,
                    Title as title,
                    labels_data
                FROM json_summaries_db.geo_summary_lookup_{year}
            """)
            
            # Copy tiger_geometries
            self.logger.info("Copying tiger_geometries...")
            prod_conn.execute("""
                CREATE TABLE tiger_geometries AS
                SELECT * FROM load_db.tiger_geometries
            """)
            
            # Detach staging databases to free memory for index creation
            self.logger.info("Detaching staging databases to free memory...")
            prod_conn.execute("DETACH json_summaries_db")
            prod_conn.execute("DETACH load_db")
            
            # Create indexes on ALL tables
            self.logger.info("Creating indexes...")
            
            try:
                self.logger.info("  - Creating index on geo_summary_lookup(geo_id)...")
                prod_conn.execute("CREATE INDEX idx_json_geo_id ON geo_summary_lookup(geo_id)")
                
                self.logger.info("  - Creating index on geo_summary_lookup(universe)...")
                prod_conn.execute("CREATE INDEX idx_json_universe ON geo_summary_lookup(universe)")
                
                self.logger.info("  - Creating index on geo_summary_lookup(title)...")
                prod_conn.execute("CREATE INDEX idx_json_title ON geo_summary_lookup(title)")
                
                self.logger.info("  - Creating index on tiger_geometries(geo_id)...")
                prod_conn.execute("CREATE INDEX idx_tiger_geo_id ON tiger_geometries(geo_id)")
                
                self.logger.info("  - Creating spatial index on tiger_geometries...")
                prod_conn.execute("CREATE INDEX idx_tiger_geom ON tiger_geometries USING RTREE(geom)")
                
                self.logger.info("✅ All indexes created successfully")
            except Exception as e:
                self.logger.warning(f"Index creation failed: {e}")
                self.logger.info("Database is functional but queries may be slower without indexes")
            
            # Create geo_lookup view
            self.logger.info("Creating geo_lookup view...")
            prod_conn.execute("""
                CREATE VIEW geo_lookup AS
                SELECT 
                    t.geo_id,
                    t.name,
                    t.geom,
                    t.aland,
                    j.universe,
                    j.title,
                    j.labels_data
                FROM tiger_geometries t
                INNER JOIN geo_summary_lookup j ON t.geo_id = j.geo_id
            """)
            
            # Get record counts
            json_count = prod_conn.execute("SELECT COUNT(*) FROM geo_summary_lookup").fetchone()[0]
            tiger_count = prod_conn.execute("SELECT COUNT(*) FROM tiger_geometries").fetchone()[0]
            
            self.logger.info(f"Production JSON summaries database created:")
            self.logger.info(f"  - geo_summary_lookup: {json_count:,} records")
            self.logger.info(f"  - tiger_geometries: {tiger_count:,} records")
            self.logger.info(f"  - View: geo_lookup")
            
            prod_conn.close()
            
        except Exception as e:
            raise ProductionDatabaseError(f"Failed to create production JSON summaries database: {e}")

