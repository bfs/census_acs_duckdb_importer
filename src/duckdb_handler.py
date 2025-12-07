"""
Simple DuckDB handler for Census ACS DuckDB Importer.

Uses DuckDB's built-in loaders for pipe-delimited files and shapefiles.
Supports staging databases for memory-efficient pipeline processing.
"""

import logging
import duckdb
from pathlib import Path
from typing import Optional

from config.settings import settings
from .staging_db_handler import StagingDatabaseHandler


class DuckDBHandler:
    """Simple DuckDB handler using built-in loaders with staging database support."""
    
    def __init__(self, database_path: Optional[Path] = None, staging_step: str = None):
        """
        Initialize the DuckDB handler with staging database strategy.
        
        Args:
            database_path: Base path for staging databases (without extension)
            staging_step: Name of the pipeline step for staging database (required)
        """
        self.logger = logging.getLogger(__name__)
        
        if not staging_step:
            raise ValueError("staging_step is required")
        
        self.staging_step = staging_step
        
        # Initialize staging database handler
        base_path = database_path if database_path else settings.get_database_path().with_suffix('')
        self.staging_handler = StagingDatabaseHandler(base_path)
        self.database_path = self.staging_handler.get_staging_database_path(staging_step)
        self.connection = None
        
        self.logger.info(f"Initialized DuckDB handler with staging database for step '{staging_step}': {self.database_path}")
    
    def initialize_database(self) -> bool:
        """
        Initialize the DuckDB database with staging strategy.
        
        Returns:
            True if initialization successful, False otherwise
        """
        try:
            # Use staging database handler to create connection with dependencies
            self.connection = self.staging_handler.create_staging_connection(
                self.staging_step, 
                attach_dependencies=True
            )
            
            self.logger.info("Database initialization completed successfully")
            return True
            
        except Exception as e:
            self.logger.error(f"Database initialization failed: {e}")
            return False
    
    def _enable_spatial_extensions(self) -> None:
        """Enable spatial extensions in DuckDB."""
        try:
            # Install and load spatial extensions
            self.connection.execute("INSTALL spatial")
            self.connection.execute("LOAD spatial")
            self.logger.info("Spatial extensions enabled")
        except Exception as e:
            self.logger.warning(f"Could not enable spatial extensions: {e}")

    def import_acs_data(self, data_path: Path | str, year: int, max_records: Optional[int] = None) -> bool:
        """
        Import ACS data from unified CSV file using DuckDB's built-in loader.
        
        Args:
            data_path: Path to the unified ACS CSV file (gzipped)
            year: Year of the ACS data
            max_records: Maximum records to import (for testing)
            
        Returns:
            True if import successful, False otherwise
        """
        try:
            self.logger.info(f"Starting ACS data import for year {year}")
            
            # Convert to Path if needed
            data_path = Path(data_path)
            
            if not data_path.exists():
                self.logger.error(f"ACS unified file not found: {data_path}")
                return False
            
            self.logger.info(f"Loading ACS unified CSV: {data_path}")
            
            # Create table name
            table_name = f"acs_unified_{year}"
            
            # Clear any existing ACS table for this year to prevent duplicates
            self.connection.execute(f"DROP TABLE IF EXISTS {table_name}")
            self.logger.info(f"Cleared existing ACS table: {table_name}")
            
            # Use DuckDB's native CSV loader for the unified file
            create_table_sql = f"""
                CREATE TABLE {table_name} AS
                SELECT * FROM read_csv_auto('{data_path}', delim='|')
            """
            
            if max_records:
                create_table_sql += f" LIMIT {max_records}"
            
            self.connection.execute(create_table_sql)
            
            # Get record count
            count_result = self.connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
            record_count = count_result[0] if count_result else 0
            
            self.logger.info(f"ACS data import completed: {record_count:,} records loaded")
            
            # Verify Table IDs were populated during parsing
            null_count = self.connection.execute(f'SELECT COUNT(*) FROM {table_name} WHERE "Table ID" IS NULL').fetchone()[0]
            populated_count = self.connection.execute(f'SELECT COUNT(DISTINCT "Table ID") FROM {table_name} WHERE "Table ID" IS NOT NULL').fetchone()[0]
            self.logger.info(f"Table ID verification: {populated_count} distinct table IDs, {null_count} null values")
            
            if null_count > 0:
                self.logger.warning(f"Found {null_count} records with NULL Table ID - this may indicate data quality issues")
            
            return True
            
        except Exception as e:
            self.logger.error(f"ACS data import failed: {e}")
            return False
    

    
    def import_table_metadata(self, metadata_path: Path | str = None) -> bool:
        """
        Import table_shells.txt as a metadata lookup table.
        
        This provides Label, Title, and Universe for each Unique ID without
        denormalizing this data in the main ACS table.
        
        Args:
            metadata_path: Path to table_shells.txt file (default: working/table_shells.txt)
            
        Returns:
            True if import successful, False otherwise
        """
        try:
            self.logger.info("Starting table metadata import from table_shells.txt")
            
            # Determine metadata path
            if metadata_path is None:
                metadata_path = Path("working") / "table_shells.txt"
            else:
                metadata_path = Path(metadata_path)
            
            if not metadata_path.exists():
                self.logger.error(f"Table shells file not found: {metadata_path}")
                return False
            
            self.logger.info(f"Loading table metadata from: {metadata_path}")
            
            # Clear any existing metadata table
            self.connection.execute("DROP TABLE IF EXISTS table_metadata")
            self.logger.info("Cleared existing table_metadata table")
            
            # Use DuckDB's native CSV loader for table_shells.txt
            # Only keep the columns we need for metadata lookup
            create_table_sql = f"""
                CREATE TABLE table_metadata AS
                SELECT 
                    "Table ID",
                    "Unique ID",
                    Line,
                    Label,
                    Title,
                    Universe
                FROM read_csv_auto('{metadata_path}', delim='|')
            """
            
            self.connection.execute(create_table_sql)
            
            # Get record count
            count_result = self.connection.execute("SELECT COUNT(*) FROM table_metadata").fetchone()
            record_count = count_result[0] if count_result else 0
            
            # Get count of unique tables
            table_count = self.connection.execute(
                "SELECT COUNT(DISTINCT \"Table ID\") FROM table_metadata"
            ).fetchone()[0]
            
            self.logger.info(
                f"Table metadata import completed: {record_count:,} records, "
                f"{table_count:,} unique tables"
            )
            
            # Create index for fast lookups
            self.connection.execute('CREATE INDEX idx_table_metadata_unique_id ON table_metadata("Unique ID")')
            self.logger.info("Created index on Unique ID for fast lookups")
            
            return True
            
        except Exception as e:
            self.logger.error(f"Table metadata import failed: {e}")
            return False
    
    def create_readable_view(self, year: int) -> bool:
        """
        Create a human-readable view that joins ACS data with metadata.
        
        This view makes it easy to explore the data without writing JOINs manually.
        
        Args:
            year: Year of the ACS data
            
        Returns:
            True if view creation successful, False otherwise
        """
        try:
            self.logger.info(f"Creating human-readable view for year {year}...")
            
            view_name = f"acs_readable_{year}"
            
            create_view_sql = f"""
                CREATE OR REPLACE VIEW {view_name} AS
                SELECT 
                    a.GEO_ID,
                    a."Table ID",
                    m."Unique ID",
                    m.Line,
                    m.Title,
                    m.Universe,
                    m.Label,
                    a.E as Estimate,
                    a.EA as Estimate_Annotation,
                    a.M as Margin_of_Error,
                    a.MA as Margin_of_Error_Annotation,
                    a.PE as Percent_Estimate,
                    a.PEA as Percent_Estimate_Annotation,
                    a.PM as Percent_Margin_of_Error,
                    a.PMA as Percent_Margin_of_Error_Annotation,
                    a.SS as Statistical_Significance
                FROM acs_unified_{year} a
                INNER JOIN table_metadata m ON a."Unique ID" = m."Unique ID"
            """
            
            self.connection.execute(create_view_sql)
            
            self.logger.info(f"Created human-readable view: {view_name}")
            self.logger.info(f"Usage: SELECT * FROM {view_name} WHERE \"Table ID\" = 'B01001' LIMIT 10")
            
            return True
            
        except Exception as e:
            self.logger.error(f"Failed to create readable view: {e}")
            return False
    
    def import_tiger_data(self, data_path: Path | str, year: int) -> bool:
        """
        Import TIGER geometry data from ZIP files using DuckDB's built-in loader.
        
        Args:
            data_path: Path to directory containing TIGER ZIP files
            year: Year of the TIGER data
            
        Returns:
            True if import successful, False otherwise
        """
        try:
            self.logger.info(f"Starting TIGER data import for year {year}")
            
            # Convert to Path if needed
            data_path = Path(data_path)
            
            # Find all ZIP files
            zip_files = list(data_path.glob("*.zip"))
            
            if not zip_files:
                self.logger.error(f"No ZIP files found in {data_path}")
                return False
            
            self.logger.info(f"Found {len(zip_files)} TIGER ZIP files")
            
            # Ensure spatial extensions are enabled for shapefile loading
            self._enable_spatial_extensions()
            
            # Track which tables we've created in this run to avoid duplicates
            created_tables = set()
            
            # Import each ZIP file
            total_records = 0
            for zip_file in zip_files:
                success, record_count = self._import_tiger_zip_file(zip_file, year, created_tables)
                if success:
                    total_records += record_count
                    self.logger.info(f"Imported {record_count:,} records from {zip_file.name}")
                else:
                    self.logger.warning(f"Failed to import {zip_file.name}")
            
            self.logger.info(f"TIGER data import completed: {total_records:,} total records")
            return True
            
        except Exception as e:
            self.logger.error(f"TIGER data import failed: {e}")
            return False

    
    def import_metadata_files(self, data_path: Path | str, year: int) -> bool:
        """
        Import geography and table shells metadata files using DuckDB's built-in loaders.
        
        Args:
            data_path: Path to directory containing metadata files
            year: Year of the data
            
        Returns:
            True if import successful, False otherwise
        """
        try:
            self.logger.info(f"Starting metadata files import for year {year}")
            
            # Convert to Path if needed
            data_path = Path(data_path)
            
            # Import geography file
            geo_file = data_path / "geography.txt"
            if geo_file.exists():
                success, record_count = self._import_geography_file(geo_file, year)
                if success:
                    self.logger.info(f"Imported {record_count} records from geography.txt")
                else:
                    self.logger.warning("Failed to import geography.txt")
            else:
                self.logger.warning("Geography file not found: geography.txt")
            
            # Import table shells file
            shells_file = data_path / "table_shells.txt"
            if shells_file.exists():
                success, record_count = self._import_table_shells_file(shells_file, year)
                if success:
                    self.logger.info(f"Imported {record_count} records from table_shells.txt")
                else:
                    self.logger.warning("Failed to import table_shells.txt")
            else:
                self.logger.warning("Table shells file not found: table_shells.txt")
            
            self.logger.info("Metadata files import completed")
            return True
            
        except Exception as e:
            self.logger.error(f"Metadata files import failed: {e}")
            return False


    
    def _import_tiger_zip_file(self, zip_file: Path, year: int, created_tables: set) -> tuple[bool, int]:
        """
        Import a single TIGER ZIP file using DuckDB's shapefile loader with zip:// protocol.
        
        Args:
            zip_file: Path to the ZIP file containing shapefiles
            year: Year of the data
            created_tables: Set to track which tables have been created in this run
            
        Returns:
            Tuple of (success, record_count)
        """
        try:
            # Parse summary level from filename
            summary_level = self._parse_tiger_filename(zip_file.name)
            
            # Create table name
            table_name = f"tiger_{summary_level}_{year}"
            

            # Unzip to temporary directory and load using DuckDB's native ST_Read
            temp_dir = self._extract_tiger_zip_to_temp(zip_file)
            if not temp_dir:
                self.logger.warning(f"Failed to extract {zip_file.name}")
                return False, 0
                
            try:
                # Find shapefile in the extracted directory
                shp_files = list(temp_dir.glob("*.shp"))
                if not shp_files:
                    self.logger.warning(f"No shapefile found in {zip_file.name}")
                    return False, 0
                
                shp_file = shp_files[0]  # Use the first shapefile found
                
                # Check if we've created this table in this run
                if table_name not in created_tables:
                    # First file for this table - drop any existing and create new
                    self.connection.execute(f"DROP TABLE IF EXISTS {table_name}")
                    create_table_sql = f"""
                        CREATE TABLE {table_name} AS 
                        SELECT * FROM ST_Read('{shp_file}')
                    """
                    self.connection.execute(create_table_sql)
                    created_tables.add(table_name)
                else:
                    # Subsequent files for this table - append data
                    insert_sql = f"""
                        INSERT INTO {table_name} 
                        SELECT * FROM ST_Read('{shp_file}')
                    """
                    self.connection.execute(insert_sql)
                
                # Count records loaded
                count_result = self.connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()
                record_count = count_result[0] if count_result else 0
                
                self.logger.info(f"Imported {record_count} records from {zip_file.name} into {table_name}")
                return True, record_count
                
            except Exception as e:
                self.logger.error(f"Failed to import {zip_file.name}: {e}")
                return False, 0
            finally:
                # Clean up temporary directory
                self._cleanup_temp_dir(temp_dir)
            
        except Exception as e:
            self.logger.error(f"Failed to import {zip_file}: {e}")
            return False, 0
    
    def _parse_tiger_filename(self, filename: str) -> str:
        """
        Parse TIGER filename to extract summary level.
        
        Args:
            filename: TIGER ZIP filename
            
        Returns:
            Summary level code
        """
        # Example filenames: 
        # tl_2023_06_tract.zip (state-specific)
        # tl_2023_state.zip (national)
        # tl_2023_county.zip (national)
        # tl_2023_cbsa.zip (national)
        # tl_2023_zcta520.zip (national)
        
        try:
            parts = filename.replace(".zip", "").split("_")
            if len(parts) >= 4:
                # State-specific files: tl_2023_06_tract.zip
                return parts[3]  # tract, bg, etc.
            elif len(parts) == 3:
                # National files: tl_2023_state.zip
                return parts[2]  # state, county, cbsa, zcta520, etc.
            return "unknown"
        except Exception as e:
            self.logger.warning(f"Failed to parse filename {filename}: {e}")
            return "unknown"
    
    
    def _extract_tiger_zip_to_temp(self, zip_file: Path) -> Optional[Path]:
        """
        Extract a TIGER ZIP file to a temporary directory.
        
        Args:
            zip_file: Path to the ZIP file to extract
            
        Returns:
            Path to temporary directory if successful, None otherwise
        """
        import tempfile
        import zipfile
        
        try:
            # Create temporary directory
            temp_dir = Path(tempfile.mkdtemp(prefix="tiger_extract_"))
            
            # Extract ZIP file
            with zipfile.ZipFile(zip_file, 'r') as zip_ref:
                zip_ref.extractall(temp_dir)
            
            self.logger.debug(f"Extracted {zip_file.name} to {temp_dir}")
            return temp_dir
            
        except Exception as e:
            self.logger.error(f"Failed to extract {zip_file.name}: {e}")
            return None
    
    def _cleanup_temp_dir(self, temp_dir: Path) -> None:
        """
        Clean up a temporary directory and all its contents.
        
        Args:
            temp_dir: Path to temporary directory to remove
        """
        import shutil
        
        try:
            if temp_dir.exists():
                shutil.rmtree(temp_dir)
                self.logger.debug(f"Cleaned up temporary directory: {temp_dir}")
        except Exception as e:
            self.logger.warning(f"Failed to cleanup temporary directory {temp_dir}: {e}")

    def close(self) -> None:
        """Close the database connection."""
        if self.connection:
            self.connection.close()
            self.connection = None
            self.logger.info("Database connection closed")
        
        if self.staging_handler:
            self.staging_handler.close_all_connections()
    
    def __enter__(self):
        """Context manager entry."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.close()
