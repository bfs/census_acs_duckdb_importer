"""
Staging database handler for managing separate database instances per pipeline step.

This module provides utilities to create and manage separate DuckDB database instances
for each step in the pipeline, allowing intermediate databases to be deleted to save
storage space or remapped to cheaper storage.
"""

import logging
from pathlib import Path
from typing import Dict, List, Optional, Set
import duckdb

from config.settings import settings


class StagingDatabaseError(Exception):
    """Custom exception for staging database errors."""
    pass


class StagingDatabaseHandler:
    """Manages separate database instances for each pipeline step."""
    
    # Define pipeline steps and their dependencies
    PIPELINE_STEPS = {
        'load': {
            'dependencies': [],
            'description': 'Initial data loading (ACS unified CSV and TIGER data)'
        },
        'percentiles': {
            'dependencies': ['load'],
            'description': 'Percentile calculations with hash-based partitioning'
        },
        'json_summaries': {
            'dependencies': ['load', 'percentiles'],
            'description': 'JSON summary lookup table creation'
        }
    }
    
    def __init__(self, base_database_path: Optional[Path] = None):
        """
        Initialize the staging database handler.
        
        Args:
            base_database_path: Base path for database files (without extension)
        """
        self.logger = logging.getLogger(__name__)
        
        if base_database_path is None:
            base_database_path = settings.get_database_path().with_suffix('')
        
        self.base_database_path = Path(base_database_path)
        self.connections: Dict[str, duckdb.DuckDBPyConnection] = {}
        
        # Ensure database directory exists
        self.base_database_path.parent.mkdir(parents=True, exist_ok=True)
        
        self.logger.info(f"Initialized staging database handler with base path: {self.base_database_path}")
    
    def get_staging_database_path(self, step_name: str) -> Path:
        """
        Get the database path for a specific pipeline step.
        
        Args:
            step_name: Name of the pipeline step
            
        Returns:
            Path to the staging database for this step
        """
        if step_name not in self.PIPELINE_STEPS:
            raise StagingDatabaseError(f"Unknown pipeline step: {step_name}")
        
        return self.base_database_path.with_suffix(f'.staging.{step_name}.db')
    
    def create_staging_connection(self, step_name: str, attach_dependencies: bool = True) -> duckdb.DuckDBPyConnection:
        """
        Create a connection to a staging database for a specific step.
        
        Args:
            step_name: Name of the pipeline step
            attach_dependencies: Whether to attach databases from dependency steps
            
        Returns:
            DuckDB connection with dependencies attached
            
        Raises:
            StagingDatabaseError: If step is unknown or dependencies are missing
        """
        if step_name not in self.PIPELINE_STEPS:
            raise StagingDatabaseError(f"Unknown pipeline step: {step_name}")
        
        # Get database path for this step
        db_path = self.get_staging_database_path(step_name)
        
        # Create connection
        connection = duckdb.connect(str(db_path))
        self.connections[step_name] = connection
        
        self.logger.info(f"Created staging database connection for step '{step_name}': {db_path}")
        
        # Attach dependency databases if requested
        if attach_dependencies:
            self._attach_dependencies(connection, step_name)
        
        return connection
    
    def _attach_dependencies(self, connection: duckdb.DuckDBPyConnection, step_name: str) -> None:
        """
        Attach databases from dependency steps to the current connection.
        
        Args:
            connection: DuckDB connection to attach databases to
            step_name: Name of the current pipeline step
            
        Raises:
            StagingDatabaseError: If dependency databases are missing
        """
        dependencies = self.PIPELINE_STEPS[step_name]['dependencies']
        
        for dep_step in dependencies:
            dep_db_path = self.get_staging_database_path(dep_step)
            
            if not dep_db_path.exists():
                raise StagingDatabaseError(
                    f"Dependency database not found for step '{dep_step}': {dep_db_path}"
                )
            
            # Attach the dependency database with an alias
            attach_sql = f"ATTACH '{dep_db_path}' AS {dep_step}_db"
            connection.execute(attach_sql)
            
            self.logger.info(f"Attached dependency database '{dep_step}' as '{dep_step}_db'")
    
    def get_connection(self, step_name: str) -> Optional[duckdb.DuckDBPyConnection]:
        """
        Get an existing connection for a pipeline step.
        
        Args:
            step_name: Name of the pipeline step
            
        Returns:
            DuckDB connection if exists, None otherwise
        """
        return self.connections.get(step_name)
    
    def close_connection(self, step_name: str) -> None:
        """
        Close the connection for a specific pipeline step.
        
        Args:
            step_name: Name of the pipeline step
        """
        if step_name in self.connections:
            self.connections[step_name].close()
            del self.connections[step_name]
            self.logger.info(f"Closed connection for step '{step_name}'")
    
    def close_all_connections(self) -> None:
        """Close all open connections."""
        for step_name in list(self.connections.keys()):
            self.close_connection(step_name)
        self.logger.info("Closed all staging database connections")
    
    def list_staging_databases(self) -> Dict[str, Dict[str, any]]:
        """
        List all staging databases and their information.
        
        Returns:
            Dictionary with step names as keys and database info as values
        """
        databases = {}
        
        for step_name in self.PIPELINE_STEPS:
            db_path = self.get_staging_database_path(step_name)
            
            info = {
                'path': db_path,
                'exists': db_path.exists(),
                'size_bytes': db_path.stat().st_size if db_path.exists() else 0,
                'description': self.PIPELINE_STEPS[step_name]['description'],
                'dependencies': self.PIPELINE_STEPS[step_name]['dependencies']
            }
            
            databases[step_name] = info
        
        return databases
    
    def cleanup_staging_database(self, step_name: str, force: bool = False) -> bool:
        """
        Delete a staging database file.
        
        Args:
            step_name: Name of the pipeline step
            force: Whether to force deletion even if other steps depend on it
            
        Returns:
            True if deletion successful, False otherwise
            
        Raises:
            StagingDatabaseError: If step has dependents and force=False
        """
        if step_name not in self.PIPELINE_STEPS:
            raise StagingDatabaseError(f"Unknown pipeline step: {step_name}")
        
        # Check if other steps depend on this one
        if not force:
            dependents = self._find_dependents(step_name)
            if dependents:
                dependent_dbs = [dep for dep in dependents if self.get_staging_database_path(dep).exists()]
                if dependent_dbs:
                    raise StagingDatabaseError(
                        f"Cannot delete '{step_name}' database - it has dependent databases: {dependent_dbs}. "
                        f"Use force=True to override."
                    )
        
        # Close connection if open
        self.close_connection(step_name)
        
        # Delete database file
        db_path = self.get_staging_database_path(step_name)
        
        if db_path.exists():
            try:
                db_path.unlink()
                self.logger.info(f"Deleted staging database: {db_path}")
                return True
            except Exception as e:
                self.logger.error(f"Failed to delete staging database {db_path}: {e}")
                return False
        else:
            self.logger.warning(f"Staging database does not exist: {db_path}")
            return True
    
    def _find_dependents(self, step_name: str) -> List[str]:
        """
        Find all steps that depend on the given step.
        
        Args:
            step_name: Name of the pipeline step
            
        Returns:
            List of step names that depend on the given step
        """
        dependents = []
        
        for other_step, info in self.PIPELINE_STEPS.items():
            if step_name in info['dependencies']:
                dependents.append(other_step)
        
        return dependents
    
    def cleanup_intermediate_databases(self, keep_final: bool = True) -> List[str]:
        """
        Clean up intermediate staging databases to save space.
        
        Args:
            keep_final: Whether to keep the final step database
            
        Returns:
            List of deleted database step names
        """
        deleted = []
        
        # Determine which databases to keep
        final_step = max(self.PIPELINE_STEPS.keys(), key=lambda x: len(self.PIPELINE_STEPS[x]['dependencies']))
        
        for step_name in self.PIPELINE_STEPS:
            # Skip final step if keep_final is True
            if keep_final and step_name == final_step:
                continue
            
            # Check if this step has no dependents with existing databases
            dependents = self._find_dependents(step_name)
            has_dependent_dbs = any(
                self.get_staging_database_path(dep).exists() 
                for dep in dependents
            )
            
            # Only delete if no dependents exist
            if not has_dependent_dbs:
                if self.cleanup_staging_database(step_name, force=False):
                    deleted.append(step_name)
        
        if deleted:
            self.logger.info(f"Cleaned up intermediate databases: {deleted}")
        else:
            self.logger.info("No intermediate databases to clean up")
        
        return deleted
    
    def get_database_size_summary(self) -> Dict[str, any]:
        """
        Get a summary of database sizes for all staging databases.
        
        Returns:
            Dictionary with size information
        """
        databases = self.list_staging_databases()
        
        total_size = sum(info['size_bytes'] for info in databases.values() if info['exists'])
        existing_count = sum(1 for info in databases.values() if info['exists'])
        
        return {
            'total_size_bytes': total_size,
            'total_size_mb': total_size / (1024 * 1024),
            'total_size_gb': total_size / (1024 * 1024 * 1024),
            'existing_databases': existing_count,
            'total_databases': len(databases),
            'databases': databases
        }
    
    def __enter__(self):
        """Context manager entry."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit."""
        self.close_all_connections()
