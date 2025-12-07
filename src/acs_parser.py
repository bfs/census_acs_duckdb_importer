"""
ACS Data Parser Module

This module parses ACS DAT files and combines them into a single unified CSV file
based on the structure defined in acs_dat_file_structure_definition.mdc.
"""

import csv
import logging
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Iterator, Set
from .config import get_enabled_tiger_level_codes


class ACSParser:
    """
    Parser for ACS DAT files that combines them into a unified CSV structure.
    
    The parser reads table_shells.txt to understand the data structure and then
    processes each DAT file to extract data into a unified format.
    """
    
    # Variable types as defined in the specification
    VARIABLE_TYPES = ['E', 'EA', 'M', 'MA', 'PE', 'PEA', 'PM', 'PMA', 'SS']
    
    def __init__(self):
        """Initialize the ACS parser."""
        self.logger = logging.getLogger(__name__)
        self.tiger_levels: Set[str] = set()
        self._load_tiger_levels()
    
    def _load_tiger_levels(self) -> None:
        """Load enabled TIGER levels from the configuration file."""
        try:
            self.tiger_levels = get_enabled_tiger_level_codes()
            self.logger.info(f"Loaded {len(self.tiger_levels)} enabled TIGER levels: {sorted(self.tiger_levels)}")
        except Exception as e:
            self.logger.error(f"Failed to load TIGER levels: {e}")
            # Continue without filtering if we can't load the config
    
    def _should_include_geoid(self, geoid: str) -> bool:
        """
        Check if a GEOID should be included based on enabled TIGER levels.
        
        Args:
            geoid: The GEOID string from the ACS data
            
        Returns:
            True if the GEOID's summary level matches an enabled TIGER level
        """
        if not self.tiger_levels:
            # If no TIGER levels loaded, include everything
            return True
        
        if len(geoid) < 3:
            # Invalid GEOID, exclude it
            return False
        
        # Extract the first 3 characters as the summary level
        summary_level = geoid[:3]
        return summary_level in self.tiger_levels
    
    def load_table_shells_from_zip(self, zip_path: Path) -> Dict[str, Dict]:
        """
        Load table shells data from table_shells.txt within a ZIP file.
        
        Args:
            zip_path: Path to the ZIP file containing ACS data
            
        Returns:
            Dictionary mapping TABLE_ID_LINE to table shell data
        """
        try:
            table_shells = {}
            
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                # Find table_shells.txt in the ZIP
                table_shells_files = [f for f in zip_ref.namelist() if f.endswith('table_shells.txt')]
                
                if not table_shells_files:
                    self.logger.error(f"No table_shells.txt found in {zip_path}")
                    return {}
                
                # Use the first table_shells.txt found
                table_shells_file = table_shells_files[0]
                self.logger.info(f"Loading table shells from {table_shells_file} in {zip_path}")
                
                with zip_ref.open(table_shells_file, 'r') as f:
                    # Read as text with UTF-8 encoding
                    content = f.read().decode('utf-8')
                    
                    # Parse CSV content
                    reader = csv.DictReader(content.splitlines(), delimiter='|')
                    self.logger.info(f"Table shells columns: {reader.fieldnames}")
                    
                    for row in reader:
                        table_id = row.get('Table ID', '')
                        line = float(row.get('Line', 0))
                        unique_id = row.get('Unique ID', '')
                        label = row.get('Label', '')
                        title = row.get('Title', '')
                        universe = row.get('Universe', '')
                        
                        # Debug: log the table_id to see what we're getting
                        if not table_id:
                            self.logger.debug(f"Empty table ID for row: {row}")
                        
                        # Use the Unique ID directly as the key, and also create TABLE_ID_LINE key
                        key_by_unique_id = unique_id
                        key_by_table_line = f"{table_id}_{line:03.0f}"
                        
                        shell_data = {
                            'table_id': table_id,
                            'line': line,
                            'unique_id': unique_id,
                            'label': label,
                            'title': title,
                            'universe': universe
                        }
                        
                        # Store with both keys if we have them
                        if unique_id:
                            table_shells[unique_id] = shell_data
                        if table_id and key_by_table_line != "_" + f"{line:03.0f}":
                            table_shells[key_by_table_line] = shell_data
            
            self.logger.info(f"Loaded {len(table_shells)} table shell entries from ZIP")
            # Debug: show some sample entries
            sample_entries = list(table_shells.items())[:3]
            for key, value in sample_entries:
                self.logger.info(f"Sample entry - Key: '{key}', Table ID: '{value['table_id']}', Line: {value['line']}")
            return table_shells
            
        except Exception as e:
            self.logger.error(f"Failed to load table shells from ZIP: {e}")
            return {}
    
    def load_table_shells(self, data_dir: Path) -> Dict[str, Dict]:
        """
        Load table shells data from table_shells.txt into a dictionary keyed by Unique ID.
        
        Args:
            data_dir: Directory containing the table_shells.txt file
            
        Returns:
            Dictionary mapping TABLE_ID_LINE to table shell data
        """
        try:
            table_shells_file = data_dir / "table_shells.txt"
            if not table_shells_file.exists():
                self.logger.error(f"Table shells file not found: {table_shells_file}")
                return {}
            
            table_shells = {}
            with open(table_shells_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f, delimiter='|')
                # Debug: log the actual column names
                self.logger.info(f"Table shells columns: {reader.fieldnames}")
                for row in reader:
                    table_id = row.get('Table ID', '')
                    line = float(row.get('Line', 0))
                    unique_id = row.get('Unique ID', '')
                    label = row.get('Label', '')
                    title = row.get('Title', '')
                    universe = row.get('Universe', '')
                    
                    # Debug: log the table_id to see what we're getting
                    if not table_id:
                        self.logger.debug(f"Empty table ID for row: {row}")
                    
                    # Use the Unique ID directly as the key, and also create TABLE_ID_LINE key
                    key_by_unique_id = unique_id
                    key_by_table_line = f"{table_id}_{line:03.0f}"
                    
                    shell_data = {
                        'table_id': table_id,
                        'line': line,
                        'unique_id': unique_id,
                        'label': label,
                        'title': title,
                        'universe': universe
                    }
                    
                    # Store with both keys if we have them
                    if unique_id:
                        table_shells[unique_id] = shell_data
                    if table_id and key_by_table_line != "_" + f"{line:03.0f}":
                        table_shells[key_by_table_line] = shell_data
            
            self.logger.info(f"Loaded {len(table_shells)} table shell entries")
            # Debug: show some sample entries
            sample_entries = list(table_shells.items())[:3]
            for key, value in sample_entries:
                self.logger.info(f"Sample entry - Key: '{key}', Table ID: '{value['table_id']}', Line: {value['line']}")
            return table_shells
            
        except Exception as e:
            self.logger.error(f"Failed to load table shells: {e}")
            return {}
    
    def iterate_dat_files_from_zip(self, zip_path: Path) -> Iterator[Tuple[str, str]]:
        """
        Iterate over DAT files within a ZIP file.
        
        Args:
            zip_path: Path to the ZIP file
            
        Yields:
            Tuple of (filename, file_content) for each DAT file
        """
        try:
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                # Find all .dat files in the ZIP
                dat_files = [f for f in zip_ref.namelist() if f.endswith('.dat')]
                
                self.logger.info(f"Found {len(dat_files)} DAT files in ZIP")
                
                for dat_file in dat_files:
                    try:
                        with zip_ref.open(dat_file, 'r') as f:
                            content = f.read().decode('utf-8')
                            yield dat_file, content
                    except Exception as e:
                        self.logger.warning(f"Failed to read {dat_file} from ZIP: {e}")
                        continue
                        
        except Exception as e:
            self.logger.error(f"Failed to iterate over ZIP file {zip_path}: {e}")
    
    def parse_dat_content(self, filename: str, content: str, table_shells: Dict[str, Dict], test_mode: bool = False) -> List[Dict]:
        """
        Parse DAT file content and extract data into unified format.
        
        Args:
            filename: Name of the DAT file
            content: Content of the DAT file as string
            table_shells: Dictionary of table shell data
            test_mode: If True, limit the number of rows processed
            
        Returns:
            List of dictionaries representing rows in unified format
        """
        try:
            self.logger.info(f"Parsing DAT file: {filename}")
            
            # Parse the CSV content
            rows = []
            reader = csv.DictReader(content.splitlines(), delimiter='|')
            
            row_count = 0
            output_count = 0
            skipped_count = 0
            
            # Get test mode limits if applicable
            max_rows = None
            if test_mode:
                from config.settings import settings
                max_rows = settings.test.max_records_per_table
                self.logger.info(f"Test mode: Limiting processing to {max_rows} rows per file")
            
            for row_data in reader:
                row_count += 1
                if row_count % 10000 == 0:  # Log progress every 10,000 rows
                    self.logger.info(f"Processing row {row_count} (output: {output_count}, skipped: {skipped_count})")
                
                unified_rows = self._process_dat_row(row_data, table_shells)
                if unified_rows:
                    rows.extend(unified_rows)
                    output_count += len(unified_rows)
                else:
                    skipped_count += 1
                
                # Break early if we've hit the test mode limit
                if test_mode and max_rows and row_count >= max_rows:
                    self.logger.info(f"Test mode: Stopping after {row_count} rows")
                    break
            
            self.logger.info(f"Processed {row_count} rows from {filename} (output: {output_count}, skipped: {skipped_count})")
            return rows
            
        except Exception as e:
            self.logger.error(f"Failed to parse DAT file {filename}: {e}")
            return []
    
    def parse_dat_file(self, dat_file_path: Path, table_shells: Dict[str, Dict], test_mode: bool = False) -> List[Dict]:
        """
        Parse a single DAT file and extract data into unified format.
        
        Args:
            dat_file_path: Path to the DAT file
            table_shells: Dictionary of table shell data
            test_mode: If True, limit the number of rows processed
            
        Returns:
            List of dictionaries representing rows in unified format
        """
        try:
            self.logger.info(f"Parsing DAT file: {dat_file_path.name}")
            
            # Read the DAT file directly
            rows = []
            with open(dat_file_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f, delimiter='|')
                
                row_count = 0
                output_count = 0
                skipped_count = 0
                
                # Get test mode limits if applicable
                max_rows = None
                if test_mode:
                    from config.settings import settings
                    max_rows = settings.test.max_records_per_table
                    self.logger.info(f"Test mode: Limiting processing to {max_rows} rows per file")
                
                for row_data in reader:
                    row_count += 1
                    if row_count % 10000 == 0:  # Log progress every 10,000 rows
                        self.logger.info(f"Processing row {row_count} (output: {output_count}, skipped: {skipped_count})")
                    unified_rows = self._process_dat_row(row_data, table_shells)
                    if unified_rows:
                        rows.extend(unified_rows)
                        output_count += len(unified_rows)
                    else:
                        skipped_count += 1
                    
                    # Break early if we've hit the test mode limit
                    if test_mode and max_rows and row_count >= max_rows:
                        self.logger.info(f"Test mode: Stopping after {row_count} rows")
                        break
            
            self.logger.info(f"Processed {row_count} rows from {dat_file_path.name} (output: {output_count}, skipped: {skipped_count})")
            return rows
            
        except Exception as e:
            self.logger.error(f"Failed to parse DAT file {dat_file_path}: {e}")
            return []
    
    def _process_dat_row(self, row_dict: Dict, table_shells: Dict[str, Dict]) -> List[Dict]:
        """
        Process a single row from a DAT file into unified format.
        
        Args:
            row_dict: Dictionary representing a row from the DAT file
            table_shells: Dictionary of table shell data
            
        Returns:
            List of unified row dictionaries
        """
        # Extract GEO_ID (first column)
        geo_id = row_dict.get('GEO_ID', '')
        
        # Filter out rows that don't match enabled TIGER levels
        if not self._should_include_geoid(geo_id):
            return []
        
        # Dictionary to accumulate data by unique ID
        unique_id_rows = {}
        
        # Process each data column
        for column_name, value in row_dict.items():
            if column_name == 'GEO_ID':
                continue
            
            # Parse column name: TABLE_ID_VARIABLE_TYPE+LINE (e.g., B11002A_E001)
            try:
                parts = column_name.split('_')
                if len(parts) != 2:
                    continue
                
                table_id = parts[0]
                var_type_line = parts[1]
                
                # Extract variable type and line from the second part (e.g., "E001" -> "E", "001")
                # Variable types can be 1-2 characters: E, M, PE, PM, etc.
                import re
                match = re.match(r'^([A-Z]{1,2})(\d+)$', var_type_line)
                if not match:
                    continue
                
                var_type = match.group(1)
                line_str = match.group(2)
                
                # Convert line to float and create keys to try
                line = float(line_str)
                table_line_key = f"{table_id}_{line:03.0f}"
                unique_id_key = f"{table_id}_{line:03.0f}"  # This should match the Unique ID pattern
                
                # Look up table shell data - try both approaches
                shell_data = None
                if table_line_key in table_shells:
                    shell_data = table_shells[table_line_key]
                elif unique_id_key in table_shells:
                    shell_data = table_shells[unique_id_key]
                else:
                    continue
                
                # Get or create row for this unique ID
                if unique_id_key not in unique_id_rows:
                    # Ensure Table ID is always populated - use shell_data first,
                    # fallback to extracting from table_id variable if empty
                    table_id_value = shell_data['table_id'] if shell_data['table_id'] else table_id
                    
                    # Only store identifiers and data - metadata (Label, Title, Universe)
                    # will be joined from table_shells metadata table
                    unique_id_rows[unique_id_key] = {
                        'GEO_ID': geo_id,
                        'Table ID': table_id_value,
                        'Unique ID': shell_data['unique_id'],
                        'Line': line
                    }
                    # Initialize all variable types to empty
                    for vt in self.VARIABLE_TYPES:
                        unique_id_rows[unique_id_key][vt] = ''
                
                # Set the value for this variable type
                unique_id_rows[unique_id_key][var_type] = value
                
            except (ValueError, IndexError) as e:
                self.logger.debug(f"Failed to parse column {column_name}: {e}")
                continue
        
        # Return the accumulated rows
        return list(unique_id_rows.values())
    
    def create_unified_csv_from_zip(self, zip_path: Path, output_path: Path, test_mode: bool = False) -> bool:
        """
        Create a unified CSV file from all DAT files within a ZIP file.
        
        Args:
            zip_path: Path to the ZIP file containing ACS data
            output_path: Path for the output CSV file
            test_mode: If True, process only a limited number of files for testing
            
        Returns:
            True if successful, False otherwise
        """
        try:
            self.logger.info(f"Creating unified CSV from ZIP: {zip_path}")
            
            # Load table shells from working directory (not from ZIP)
            table_shells = self.load_table_shells(Path("working"))
            if not table_shells:
                self.logger.error("Failed to load table shells from working directory")
                return False
            
            # Create output directory if it doesn't exist
            output_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Define CSV columns
            csv_columns = ['GEO_ID', 'Table ID', 'Unique ID', 'Label', 'Title', 'Universe', 'Line'] + self.VARIABLE_TYPES
            
            # Count total DAT files first for progress tracking
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                dat_files = [f for f in zip_ref.namelist() if f.endswith('.dat')]
                total_files = len(dat_files)
            
            # In test mode, limit the number of files processed
            if test_mode:
                from config.settings import settings
                max_files = settings.test.max_files_per_zip
                if total_files > max_files:
                    self.logger.info(f"Test mode: Limiting processing to {max_files} files out of {total_files}")
                    total_files = max_files
                else:
                    self.logger.info(f"Test mode: Processing all {total_files} files")
            else:
                self.logger.info(f"Found {total_files} DAT files to process")
            
            # Process all DAT files from ZIP and write to CSV with gzip compression
            import gzip
            with gzip.open(output_path, 'wt', newline='', encoding='utf-8') as csvfile:
                writer = csv.DictWriter(csvfile, fieldnames=csv_columns, delimiter='|')
                writer.writeheader()
                
                total_rows = 0
                file_count = 0
                for filename, content in self.iterate_dat_files_from_zip(zip_path):
                    file_count += 1
                    self.logger.info(f"Processing file {file_count}/{total_files}: {filename}")
                    
                    rows = self.parse_dat_content(filename, content, table_shells, test_mode)
                    for row in rows:
                        writer.writerow(row)
                    total_rows += len(rows)
                    
                    self.logger.info(f"Completed file {file_count}/{total_files}: {filename} ({len(rows)} rows)")
                    
                    # Break early if in test mode and we've reached the limit
                    if test_mode and file_count >= total_files:
                        break
            
            self.logger.info(f"Successfully created unified CSV (gzipped): {output_path}")
            self.logger.info(f"Total rows written: {total_rows}")
            return True
            
        except Exception as e:
            self.logger.error(f"Failed to create unified CSV from ZIP: {e}")
            return False
    
    def create_unified_csv(self, year: int, output_path: Path, test_mode: bool = False) -> bool:
        """
        Create a unified CSV file from all DAT files for the given year.
        
        Args:
            year: Year of the ACS data
            output_path: Path for the output CSV file
            test_mode: If True, process only a limited number of files and rows for testing
            
        Returns:
            True if successful, False otherwise
        """
        try:
            self.logger.info(f"Creating unified CSV for year {year}")
            
            # First try to find a ZIP file
            zip_files = list(Path("working").glob("*.zip"))
            if zip_files:
                # Use the first ZIP file found
                zip_path = zip_files[0]
                self.logger.info(f"Found ZIP file: {zip_path}")
                return self.create_unified_csv_from_zip(zip_path, output_path, test_mode)
            
            # Fall back to looking for extracted files
            data_dir = Path("working")
            if not data_dir.exists():
                self.logger.error(f"Data directory not found: {data_dir}")
                return False
            
            # Load table shells
            table_shells = self.load_table_shells(data_dir)
            if not table_shells:
                self.logger.error("Failed to load table shells")
                return False
            
            # Find all DAT files
            dat_files = list(data_dir.glob("*.dat"))
            
            if not dat_files:
                self.logger.error(f"No DAT files found in {data_dir}")
                return False
            
            # In test mode, limit the number of files processed
            if test_mode:
                from config.settings import settings
                max_files = settings.test.max_files_per_zip
                if len(dat_files) > max_files:
                    self.logger.info(f"Test mode: Limiting processing to {max_files} files out of {len(dat_files)}")
                    dat_files = dat_files[:max_files]
                else:
                    self.logger.info(f"Test mode: Processing all {len(dat_files)} files")
            
            self.logger.info(f"Found {len(dat_files)} DAT files to process")
            
            # Create output directory if it doesn't exist
            output_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Define CSV columns - metadata (Label, Title, Universe) stored separately in table_shells
            csv_columns = ['GEO_ID', 'Table ID', 'Unique ID', 'Line'] + self.VARIABLE_TYPES
            
            # Process all DAT files and write to CSV with gzip compression
            import gzip
            with gzip.open(output_path, 'wt', newline='', encoding='utf-8') as csvfile:
                writer = csv.DictWriter(csvfile, fieldnames=csv_columns, delimiter='|')
                writer.writeheader()
                
                total_rows = 0
                total_files = len(dat_files)
                for file_index, dat_file in enumerate(dat_files, 1):
                    self.logger.info(f"Processing file {file_index}/{total_files}: {dat_file.name}")
                    
                    rows = self.parse_dat_file(dat_file, table_shells, test_mode)
                    for row in rows:
                        writer.writerow(row)
                    total_rows += len(rows)
                    
                    self.logger.info(f"Completed file {file_index}/{total_files}: {dat_file.name} ({len(rows)} rows)")
            
            self.logger.info(f"Successfully created unified CSV (gzipped): {output_path}")
            self.logger.info(f"Total rows written: {total_rows}")
            return True
            
        except Exception as e:
            self.logger.error(f"Failed to create unified CSV: {e}")
            return False
