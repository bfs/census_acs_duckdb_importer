"""
Configuration settings for Census ACS DuckDB Importer.
"""

from pathlib import Path
from dataclasses import dataclass


@dataclass
class CensusConfig:
    """Configuration for Census data sources."""
    base_url: str = "https://www2.census.gov/programs-surveys/acs/summary_file"


@dataclass
class DatabaseConfig:
    """Configuration for DuckDB database."""
    enable_spatial: bool = True


@dataclass
class LoggingConfig:
    """Configuration for logging."""
    level: str = "INFO"
    file: Path | None = None
    console: bool = True


@dataclass
class TestConfig:
    """Configuration for test mode behavior."""
    max_records_per_table: int = 1000
    max_files_per_zip: int = 1


@dataclass
class PercentileConfig:
    """Configuration for percentile processing.
      """
    production_partitions: int = 96
    test_partitions: int = 2
    temp_directory_size: str = "300GiB"
    memory_limit: str = "20GB" 
    threads: int = 32


class Settings:
    """Main settings class."""
    
    def __init__(self):
        self.census = CensusConfig()
        self.database = DatabaseConfig()
        self.logging = LoggingConfig()
        self.test = TestConfig()
        self.percentiles = PercentileConfig()
    
    def get_database_path(self) -> Path:
        """Get the default database path."""
        return Path("output/census_acs.db")
    
    def get_temp_dir(self) -> Path:
        """Get the default temp directory path."""
        return Path("working")


# Global settings instance
settings = Settings()


