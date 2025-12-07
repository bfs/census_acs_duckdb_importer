"""
Main entry point for Census ACS DuckDB Importer.

Provides CLI interface for downloading and importing ACS data.
"""

import click
import platform
from pathlib import Path
from typing import Optional

from config.settings import settings
from .downloader import CensusDataDownloader
from .tiger_downloader import TIGERDownloader
from .duckdb_handler import DuckDBHandler
from .acs_parser import ACSParser
from .percentile_processor import PercentileProcessor, load_active_summary_levels, PercentileProcessorError
from .json_summary_processor import JsonSummaryProcessor, JsonSummaryProcessorError
from .production_db_processor import ProductionDatabaseProcessor, ProductionDatabaseError
from .utils import setup_logging, format_file_size


class OrderedGroup(click.Group):
    """Click Group that lists commands in the order they were added."""
    
    def list_commands(self, ctx: click.Context) -> list[str]:
        """Return commands in order of definition, not alphabetically."""
        return list(self.commands)


@click.group(cls=OrderedGroup)
@click.option('--log-level', default='INFO', help='Logging level')
@click.option('--log-file', type=click.Path(), help='Log file path')
def cli(log_level: str, log_file: Optional[str]):
    """Census ACS DuckDB Importer - Download and import ACS data."""
    # Set up logging
    log_file_path = Path(log_file) if log_file else settings.logging.file
    setup_logging(
        level=log_level,
        log_file=log_file_path,
        console=settings.logging.console
    )


@cli.command()
@click.option('--year', type=int, help='Specific year to download (default: latest)')
@click.option('--database', type=click.Path(), help='Database file path (unused, for consistency)')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (unused, for consistency)')
def download_acs(year: Optional[int], database: Optional[str], test_mode: bool):
    """Download latest ACS data by default (unless year specified)."""
    downloader = CensusDataDownloader()
    
    if year is None:
        click.echo("🔍 Finding and downloading latest ACS data...")
        year = downloader.find_latest_acs_year()
        if year is None:
            click.echo("❌ No ACS data found")
            return
        click.echo(f"✅ Found latest ACS data for year {year}")
    else:
        click.echo(f"🔍 Downloading ACS data for specified year {year}...")
    
    click.echo(f"📥 Downloading ACS data for year {year}...")
    zip_path = downloader.download_acs_data(year)
    
    if zip_path is None:
        click.echo("❌ Download failed")
        return
    
    click.echo(f"✅ Download completed: {zip_path}")
    click.echo("📦 Data will be processed directly from ZIP file (no extraction needed)")


@cli.command()
@click.option('--year', type=int, help='Specific year to download (default: latest)')
@click.option('--database', type=click.Path(), help='Database file path (unused, for consistency)')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (unused, for consistency)')
@click.option('--level', type=str, help='Specific TIGER level to download (e.g., state, county, tract)')
def download_tiger(year: Optional[int], database: Optional[str], test_mode: bool, level: Optional[str]):
    """Download TIGER geographic boundary data."""
    if year is None:
        # Use the same year as ACS data for consistency
        acs_downloader = CensusDataDownloader()
        year = acs_downloader.find_latest_acs_year()
        if year is None:
            click.echo("❌ Could not determine ACS year for TIGER download")
            return
    
    click.echo(f"🗺️ Downloading TIGER data for year {year}")
    
    tiger_downloader = TIGERDownloader()
    
    # Get available levels
    available_levels = tiger_downloader.get_available_tiger_levels(year)
    
    if not available_levels:
        click.echo("❌ No TIGER data available for this year")
        return
    
    click.echo(f"📋 Available TIGER levels: {', '.join([level['name'] for level in available_levels])}")
    
    # Download TIGER data
    downloaded_files = tiger_downloader.download_tiger_data(year, level)
    
    if not downloaded_files:
        click.echo("❌ No TIGER files downloaded")
        return
    
    click.echo(f"✅ Downloaded {len(downloaded_files)} TIGER files")
    click.echo("📦 TIGER data will be processed directly from ZIP files (no extraction needed)")


@cli.command()
@click.option('--year', type=int, required=True, help='Year of the ACS data')
@click.option('--database', type=click.Path(), help='Database file path (unused, for consistency)')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (process limited data)')
@click.option('--output', type=click.Path(), help='Output CSV file path')
def parse_acs(year: int, database: Optional[str], test_mode: bool, output: Optional[str]):
    """Parse ACS DAT files into a unified CSV format."""
    click.echo(f"🔧 Parsing ACS data for year {year}...")
    
    # Look for ZIP file first
    zip_path = Path("working") / f"acs_{year}" / f"acs_{year}_5yr_data.zip"
    if not zip_path.exists():
        click.echo(f"❌ ZIP file not found: {zip_path}")
        click.echo("Please run 'download' first to download ACS data")
        return
    
    # Determine output path
    if output:
        output_path = Path(output)
    else:
        output_path = Path("output") / f"acs_unified_{year}.csv.gz"
    
    # Initialize ACS parser and create unified CSV from ZIP
    parser = ACSParser()
    if parser.create_unified_csv_from_zip(zip_path, output_path, test_mode=test_mode):
        click.echo(f"✅ Successfully created unified CSV: {output_path}")
        if test_mode:
            click.echo("🧪 Test mode: Limited data processing completed")
    else:
        click.echo("❌ Failed to create unified CSV")


@cli.command()
@click.option('--year', type=int, help='Year of the data being processed')
@click.option('--database', type=click.Path(), help='Database file path')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (process limited data)')
@click.option('--data-path', type=click.Path(exists=True), help='Path to extracted ACS data or ZIP file')
def load(year: Optional[int], database: Optional[str], test_mode: bool, data_path: Optional[str]):
    """Load ACS data into DuckDB database."""
    if data_path is None:
        # Look for data in default location
        data_path = settings.get_temp_dir()
        if not data_path.exists():
            click.echo("❌ No data directory found. Please run download first or specify --data-path")
            return
    
    # Determine database path
    if database:
        db_path = Path(database)
    else:
        db_path = settings.get_database_path()
    
    click.echo(f"🗄️ Loading ACS data from {data_path} into DuckDB database")
    
    # Initialize DuckDB handler with staging database for 'load' step
    handler = DuckDBHandler(db_path, staging_step='load')
    
    click.echo("🔧 Initializing staging database for 'load' step...")
    if not handler.initialize_database():
        click.echo("❌ Database initialization failed")
        return
    
    # Import table metadata first (needed for human-readable views)
    click.echo("📋 Importing table metadata from table_shells.txt...")
    if not handler.import_table_metadata():
        click.echo("❌ Table metadata import failed")
        return
    
    # Import ACS data
    click.echo("📥 Importing ACS data...")
    acs_data_path = Path("output/acs_unified_" + str(year) + ".csv.gz")
    max_records = settings.test.max_records_per_table if test_mode else None
    if not handler.import_acs_data(acs_data_path, year, max_records=max_records):
        click.echo("❌ ACS data import failed")
        return
    
    tiger_data_path = Path("working") / f"tiger_{year}"
    if not handler.import_tiger_data(tiger_data_path, year):
        click.echo(f"⚠️ TIGER data import failed for {tiger_data_path}")

    # Create human-readable view for exploration
    click.echo("🔍 Creating human-readable view...")
    if handler.create_readable_view(year):
        click.echo(f"✅ View created: acs_readable_{year}")
    else:
        click.echo("⚠️ Failed to create readable view (non-critical)")
    
    click.echo("✅ Data loading completed")
    handler.close()


@cli.command()
@click.option('--year', type=int, help='Specific year to process (default: latest)')
@click.option('--database', type=click.Path(), help='Database file path')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (fewer partitions)')
def percentiles(year: Optional[int], database: Optional[str], test_mode: bool):
    """Calculate percentiles for ACS data using hash-based partitioning."""
    # Determine year
    if year is None:
        downloader = CensusDataDownloader()
        year = downloader.find_latest_acs_year()
        if year is None:
            click.echo("❌ No ACS data found")
            return
        click.echo(f"Using latest ACS data for year {year}")
    
    # Set up database path for staging
    db_path = Path(database) if database else settings.get_database_path()
    
    click.echo(f"🔢 Calculating percentiles for ACS {year} data...")
    click.echo(f"Using staging database strategy with base path: {db_path.with_suffix('')}")
    
    if test_mode:
        click.echo("⚠️ Running in test mode (fewer partitions)")
    
    try:
        # Load configuration
        active_summary_levels = load_active_summary_levels()
        click.echo(f"📋 Processing {len(active_summary_levels)} summary levels: {sorted(active_summary_levels)}")
        
        # Initialize database handler with staging database for 'percentiles' step
        handler = DuckDBHandler(str(db_path), staging_step='percentiles')
        if not handler.initialize_database():
            click.echo("❌ Failed to initialize database")
            return
            
        # Initialize processor
        processor = PercentileProcessor(handler.connection, active_summary_levels, handler.logger)
        
        # Process percentiles
        total_records = processor.process_percentiles(year, test_mode)
        
        click.echo("✅ Percentile calculation completed successfully")
        click.echo(f"📊 Final table contains {total_records:,} records with percentiles")
        
        handler.close()
        
    except PercentileProcessorError as e:
        click.echo(f"❌ Percentile calculation failed: {e}")
    except Exception as e:
        click.echo(f"❌ Unexpected error: {e}")


@cli.command()
@click.option('--year', type=int, help='Specific year to process (default: latest)')
@click.option('--database', type=click.Path(), help='Database file path')
@click.option('--test-mode/--no-test-mode', default=False, help='Enable test mode (fewer partitions)')
@click.option('--table-list', type=click.Path(exists=True), default=None, 
              help='Path to table_list.csv filter file (default: config/table_list.csv if exists, otherwise process all tables)')
def json_summaries(year: Optional[int], database: Optional[str], test_mode: bool, table_list: Optional[str]):
    """Create JSON summary lookup table for all GEO_IDs using hash-based partitioning.
    
    This command loads table_list.csv dynamically to filter which tables are included.
    You can create multiple production databases with different filters by:
    1. Creating different table_list CSV files (e.g., housing.csv, demographics.csv)
    2. Running this command multiple times with --table-list pointing to each file
    3. Each run creates a separate json_summaries database from the same load/percentiles data
    """
    # Determine year
    if year is None:
        downloader = CensusDataDownloader()
        year = downloader.find_latest_acs_year()
        if year is None:
            click.echo("❌ No ACS data found")
            return
        click.echo(f"Using latest ACS data for year {year}")
    
    # Set up database path for staging
    db_path = Path(database) if database else settings.get_database_path()
    
    click.echo(f"📊 Creating JSON summary lookup table for ACS {year} data...")
    click.echo(f"Using staging database strategy with base path: {db_path.with_suffix('')}")
    
    # Determine table list to use
    if table_list is None:
        # Check if default exists
        default_table_list = Path('config/table_list.csv')
        if default_table_list.exists():
            table_list = str(default_table_list)
            click.echo(f"📋 Using default table filter: {table_list}")
        else:
            click.echo("📋 No table filter specified - processing ALL tables")
    else:
        click.echo(f"📋 Filtering with table list: {table_list}")
    
    if test_mode:
        click.echo("⚠️ Running in test mode (fewer partitions)")
    
    try:
        # Initialize database handler with staging database for 'json_summaries' step
        handler = DuckDBHandler(str(db_path), staging_step='json_summaries')
        if not handler.initialize_database():
            click.echo("❌ Failed to initialize database")
            return
            
        # Initialize processor
        processor = JsonSummaryProcessor(handler.connection, handler.logger)
        
        # Process JSON summaries with specified table list filter
        total_geo_ids = processor.process_json_summaries(year, test_mode, table_list_path=table_list)
        
        click.echo("✅ JSON summary processing completed successfully")
        click.echo(f"📊 Lookup table contains {total_geo_ids:,} records with JSON summaries")
        click.echo(f"💡 Usage: SELECT labels_data FROM geo_summary_lookup_{year} WHERE GEO_ID = 'your_geo_id' AND Universe = 'your_universe'")
        
        handler.close()
        
    except JsonSummaryProcessorError as e:
        click.echo(f"❌ JSON summary processing failed: {e}")
    except Exception as e:
        click.echo(f"❌ Unexpected error: {e}")


@cli.command()
@click.option('--year', type=int, required=True, help='Census year to create production databases for')
@click.option('--database', type=click.Path(), help='Base staging database path')
def create_production(year: int, database: Optional[str]):
    """Create production-ready databases with unified TIGER and normalized columns.
    
    This command creates two compact production databases from staging data:
    - census_acs.production.percentiles.db: Percentiles with metadata and geography
    - census_acs.production.json_summaries.db: JSON summaries with geo lookup
    
    Both databases include:
    - Unified TIGER geometries across all summary levels
    - Normalized column names (snake_case)
    - Optimized indexes for query patterns
    - Views that hide JOIN complexity
    """
    # Determine base database path
    if database:
        base_path = Path(database).with_suffix('')
    else:
        base_path = settings.get_database_path().with_suffix('')
    
    click.echo("🏭 Creating Production Databases")
    click.echo("=" * 50)
    click.echo(f"Year: {year}")
    click.echo(f"Base staging path: {base_path}")
    click.echo()
    
    try:
        # Initialize connections to all staging databases
        click.echo("📂 Opening staging databases...")
        
        load_db_path = f"{base_path}.staging.load.db"
        percentiles_db_path = f"{base_path}.staging.percentiles.db"
        json_db_path = f"{base_path}.staging.json_summaries.db"
        
        # Verify staging databases exist
        for path in [load_db_path, percentiles_db_path, json_db_path]:
            if not Path(path).exists():
                click.echo(f"❌ Staging database not found: {path}")
                click.echo("Please run the pipeline first to create staging databases.")
                return
        
        # Open connections
        import duckdb
        import structlog
        
        logger = structlog.get_logger()
        
        load_conn = duckdb.connect(load_db_path, read_only=True)
        percentiles_conn = duckdb.connect(percentiles_db_path, read_only=True)
        json_conn = duckdb.connect(json_db_path, read_only=True)
        
        # Enable spatial extensions in load_conn (for unified TIGER creation)
        load_conn.execute("INSTALL spatial")
        load_conn.execute("LOAD spatial")
        
        click.echo("✅ All staging databases opened")
        click.echo()
        
        # Initialize production processor
        processor = ProductionDatabaseProcessor(
            load_connection=load_conn,
            percentiles_connection=percentiles_conn,
            json_connection=json_conn,
            load_db_path=load_db_path,
            percentiles_db_path=percentiles_db_path,
            json_db_path=json_db_path,
            logger=logger
        )
        
        # Step 1: Create unified TIGER table in load database
        # Need to reopen load_conn as read-write for this step
        load_conn.close()
        load_conn = duckdb.connect(load_db_path)
        load_conn.execute("INSTALL spatial")
        load_conn.execute("LOAD spatial")
        
        # Recreate processor with read-write connection
        processor = ProductionDatabaseProcessor(
            load_connection=load_conn,
            percentiles_connection=percentiles_conn,
            json_connection=json_conn,
            load_db_path=load_db_path,
            percentiles_db_path=percentiles_db_path,
            json_db_path=json_db_path,
            logger=logger
        )
        
        click.echo("🗺️ Creating unified TIGER geometries table...")
        tiger_count = processor.create_unified_tiger_table(year)
        click.echo(f"✅ Unified TIGER table created with {tiger_count:,} records")
        click.echo()
        
        # Step 2: Create production percentiles database
        percentiles_prod_path = Path(f"{base_path}.production.percentiles.db")
        click.echo(f"📊 Creating production percentiles database...")
        click.echo(f"Output: {percentiles_prod_path}")
        
        if percentiles_prod_path.exists():
            click.echo("⚠️ Existing production database will be overwritten")
            percentiles_prod_path.unlink()
        
        processor.create_percentiles_production_db(year, percentiles_prod_path)
        
        # Show size
        size_mb = percentiles_prod_path.stat().st_size / (1024 * 1024)
        click.echo(f"✅ Production percentiles database created ({size_mb:.1f} MB)")
        click.echo()
        
        # Step 3: Create production JSON summaries database
        json_prod_path = Path(f"{base_path}.production.json_summaries.db")
        click.echo(f"📦 Creating production JSON summaries database...")
        click.echo(f"Output: {json_prod_path}")
        
        if json_prod_path.exists():
            click.echo("⚠️ Existing production database will be overwritten")
            json_prod_path.unlink()
        
        processor.create_json_summaries_production_db(year, json_prod_path)
        
        # Show size
        size_mb = json_prod_path.stat().st_size / (1024 * 1024)
        click.echo(f"✅ Production JSON summaries database created ({size_mb:.1f} MB)")
        click.echo()
        
        # Close connections
        load_conn.close()
        percentiles_conn.close()
        json_conn.close()
        
        # Summary
        click.echo("=" * 50)
        click.echo("🎉 Production databases created successfully!")
        click.echo()
        click.echo("📊 Percentiles Database:")
        click.echo(f"  Path: {percentiles_prod_path}")
        click.echo("  Views:")
        click.echo("    - acs_percentiles_readable (no geography)")
        click.echo("    - acs_percentiles_with_geo (with geography)")
        click.echo("  Example query (no geo):")
        click.echo("    SELECT * FROM acs_percentiles_readable")
        click.echo("    WHERE universe = 'Total population' AND title LIKE '%Sex by Age%'")
        click.echo()
        click.echo("📦 JSON Summaries Database:")
        click.echo(f"  Path: {json_prod_path}")
        click.echo("  View:")
        click.echo("    - geo_lookup (geography + JSON)")
        click.echo("  Example query (lat/lng):")
        click.echo("    SELECT geo_id, name, universe, title, labels_data")
        click.echo("    FROM geo_lookup")
        click.echo("    WHERE ST_Contains(geom, ST_Point(-122.4194, 37.7749))")
        
    except ProductionDatabaseError as e:
        click.echo(f"❌ Production database creation failed: {e}")
    except Exception as e:
        click.echo(f"❌ Unexpected error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == '__main__':
    cli()
