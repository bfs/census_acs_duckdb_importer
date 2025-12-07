"""
TIGER data downloader for Census ACS DuckDB Importer.

Handles downloading TIGER geographic boundary files from Census.gov.
"""

import os
import logging
from pathlib import Path
from typing import Optional, Dict, List, Tuple
import requests
from urllib.parse import urljoin

from config.settings import settings
from .utils import setup_logging, retry_on_failure, format_file_size, safe_filename, extract_zip_file
from .config import load_tiger_levels


class TIGERDownloader:
    """Handles downloading of TIGER geographic boundary data."""
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Census-ACS-DuckDB-Importer/1.0'
        })
        # Handle SSL certificate issues
        self.session.verify = False
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        
        # Load TIGER configuration
        self.tiger_config = self._load_tiger_config()
        
        # State FIPS codes for multi-file levels
        self.state_fips_codes = {
            "01": "Alabama", "02": "Alaska", "04": "Arizona", "05": "Arkansas", "06": "California",
            "08": "Colorado", "09": "Connecticut", "10": "Delaware", "11": "District of Columbia",
            "12": "Florida", "13": "Georgia", "15": "Hawaii", "16": "Idaho", "17": "Illinois",
            "18": "Indiana", "19": "Iowa", "20": "Kansas", "21": "Kentucky", "22": "Louisiana",
            "23": "Maine", "24": "Maryland", "25": "Massachusetts", "26": "Michigan", "27": "Minnesota",
            "28": "Mississippi", "29": "Missouri", "30": "Montana", "31": "Nebraska", "32": "Nevada",
            "33": "New Hampshire", "34": "New Jersey", "35": "New Mexico", "36": "New York",
            "37": "North Carolina", "38": "North Dakota", "39": "Ohio", "40": "Oklahoma",
            "41": "Oregon", "42": "Pennsylvania", "44": "Rhode Island", "45": "South Carolina",
            "46": "South Dakota", "47": "Tennessee", "48": "Texas", "49": "Utah", "50": "Vermont",
            "51": "Virginia", "53": "Washington", "54": "West Virginia", "55": "Wisconsin", "56": "Wyoming"
        }
    
    def _load_tiger_config(self) -> Dict:
        """Load TIGER configuration from TOML file."""
        try:
            config = load_tiger_levels()
            self.logger.info(f"Loaded TIGER configuration with {len(config)} active levels")
            return config
        except Exception as e:
            self.logger.error(f"Failed to load TIGER config: {e}")
            return {}
    
    def _build_tiger_url(self, year: int, tiger_file: str, state_fips: Optional[str] = None) -> str:
        """
        Build the URL for TIGER data file.
        
        Args:
            year: Year to build URL for
            tiger_file: TIGER file type (e.g., STATE, COUNTY, TRACT)
            state_fips: State FIPS code for multi-file levels (e.g., "06" for California)
            
        Returns:
            Complete URL for the TIGER data file
        """
        base_url = f"https://www2.census.gov/geo/tiger/TIGER{year}"
        
        # Some levels are single nationwide files, others are split by state
        if state_fips:
            # Multi-file level (e.g., tract, bg) - split by state
            return f"{base_url}/{tiger_file}/tl_{year}_{state_fips}_{tiger_file.lower()}.zip"
        else:
            # Single-file level (e.g., state, county, cbsa, zcta)
            return f"{base_url}/{tiger_file}/tl_{year}_us_{tiger_file.lower()}.zip"
    
    @retry_on_failure(max_retries=2, delay=1.0)
    def _check_url_exists(self, url: str) -> bool:
        """
        Check if a URL exists by making a HEAD request.
        
        Args:
            url: URL to check
            
        Returns:
            True if URL exists, False otherwise
        """
        try:
            response = self.session.head(url, timeout=30)
            return response.status_code == 200
        except Exception as e:
            self.logger.debug(f"URL check failed for {url}: {e}")
            return False
    
    def get_available_tiger_levels(self, year: int) -> List[Dict]:
        """
        Get list of available TIGER levels for a given year.
        
        Args:
            year: Year to check
            
        Returns:
            List of available TIGER level configurations
        """
        available_levels = []
        
        for level_name, level_config in self.tiger_config.items():
            tiger_file = level_config['tiger_file']
            
            # Check if this is a multi-file level (tract, bg, etc.)
            is_multi_file = tiger_file in ['TRACT', 'BG']
            
            if is_multi_file:
                # For multi-file levels, check if at least one state file exists
                has_any_state = False
                for state_fips in self.state_fips_codes.keys():
                    url = self._build_tiger_url(year, tiger_file, state_fips)
                    if self._check_url_exists(url):
                        has_any_state = True
                        break
                
                if has_any_state:
                    available_levels.append({
                        'name': level_name,
                        'config': level_config,
                        'url': None,  # Will be built per state
                        'is_multi_file': True
                    })
                    self.logger.debug(f"TIGER level {level_name} ({tiger_file}) available for year {year} (multi-file)")
            else:
                # Single-file level
                url = self._build_tiger_url(year, tiger_file)
                if self._check_url_exists(url):
                    available_levels.append({
                        'name': level_name,
                        'config': level_config,
                        'url': url,
                        'is_multi_file': False
                    })
                    self.logger.debug(f"TIGER level {level_name} ({tiger_file}) available for year {year}")
                else:
                    self.logger.debug(f"TIGER level {level_name} ({tiger_file}) not available for year {year}")
        
        self.logger.info(f"Found {len(available_levels)} available TIGER levels for year {year}")
        return available_levels
    
    def download_tiger_data(self, year: int, level_name: Optional[str] = None) -> List[Path]:
        """
        Download TIGER data for specified year and level(s).
        
        Args:
            year: Year to download data for
            level_name: Specific level to download (None for all configured levels)
            
        Returns:
            List of paths to downloaded files
        """
        downloaded_files = []
        
        # Get available levels
        available_levels = self.get_available_tiger_levels(year)
        
        if not available_levels:
            self.logger.error(f"No TIGER data available for year {year}")
            return downloaded_files
        
        # Filter by specific level if requested
        if level_name:
            available_levels = [level for level in available_levels if level['name'] == level_name]
            if not available_levels:
                self.logger.error(f"TIGER level '{level_name}' not available for year {year}")
                return downloaded_files
        
        # Create download directory
        download_dir = Path("working") / f"tiger_{year}"
        download_dir.mkdir(parents=True, exist_ok=True)
        
        # Download each level
        for level in available_levels:
            level_name = level['name']
            level_config = level['config']
            tiger_file = level_config['tiger_file']
            is_multi_file = level.get('is_multi_file', False)
            
            self.logger.info(f"Downloading TIGER {level_name} ({tiger_file}) for year {year}")
            
            if is_multi_file:
                # Download multi-file level (one file per state)
                downloaded_files.extend(self._download_multi_file_level(year, tiger_file, download_dir))
            else:
                # Download single-file level
                url = level['url']
                filename = safe_filename(f"tl_{year}_{tiger_file.lower()}.zip")
                local_path = download_dir / filename
                
                # Check if file already exists
                if local_path.exists():
                    file_size = local_path.stat().st_size
                    self.logger.info(f"File already exists: {local_path} ({format_file_size(file_size)})")
                    
                    # Validate existing file
                    if self._validate_zip_file(local_path):
                        downloaded_files.append(local_path)
                        continue
                    else:
                        self.logger.warning(f"Existing file is invalid, re-downloading: {local_path}")
                
                # Download the file
                try:
                    self._download_file(url, local_path)
                    
                    # Validate downloaded file
                    if self._validate_zip_file(local_path):
                        downloaded_files.append(local_path)
                        self.logger.info(f"Successfully downloaded: {local_path}")
                    else:
                        self.logger.error(f"Downloaded file is invalid: {local_path}")
                        if local_path.exists():
                            local_path.unlink()
                            
                except Exception as e:
                    self.logger.error(f"Failed to download {url}: {e}")
                    if local_path.exists():
                        local_path.unlink()
        
        return downloaded_files
    
    def _download_multi_file_level(self, year: int, tiger_file: str, download_dir: Path) -> List[Path]:
        """
        Download a multi-file TIGER level (one file per state).
        
        Args:
            year: Year to download
            tiger_file: TIGER file type (e.g., TRACT, BG)
            download_dir: Directory to save files
            
        Returns:
            List of downloaded file paths
        """
        downloaded_files = []
        
        for state_fips, state_name in self.state_fips_codes.items():
            url = self._build_tiger_url(year, tiger_file, state_fips)
            
            # Check if this state file exists
            if not self._check_url_exists(url):
                self.logger.debug(f"TIGER {tiger_file} not available for {state_name} ({state_fips})")
                continue
            
            # Determine local filename
            filename = safe_filename(f"tl_{year}_{state_fips}_{tiger_file.lower()}.zip")
            local_path = download_dir / filename
            
            # Check if file already exists
            if local_path.exists():
                file_size = local_path.stat().st_size
                self.logger.debug(f"File already exists: {local_path} ({format_file_size(file_size)})")
                
                # Validate existing file
                if self._validate_zip_file(local_path):
                    downloaded_files.append(local_path)
                    continue
                else:
                    self.logger.warning(f"Existing file is invalid, re-downloading: {local_path}")
            
            # Download the file
            try:
                self.logger.debug(f"Downloading {state_name} ({state_fips}) {tiger_file}")
                self._download_file(url, local_path)
                
                # Validate downloaded file
                if self._validate_zip_file(local_path):
                    downloaded_files.append(local_path)
                    self.logger.debug(f"Successfully downloaded: {local_path}")
                else:
                    self.logger.error(f"Downloaded file is invalid: {local_path}")
                    if local_path.exists():
                        local_path.unlink()
                        
            except Exception as e:
                self.logger.error(f"Failed to download {url}: {e}")
                if local_path.exists():
                    local_path.unlink()
        
        self.logger.info(f"Downloaded {len(downloaded_files)} {tiger_file} files for {year}")
        return downloaded_files
    
    def _download_file(self, url: str, local_path: Path) -> None:
        """
        Download a file from URL to local path.
        
        Args:
            url: URL to download from
            local_path: Local path to save to
        """
        response = self.session.get(url, stream=True, timeout=300)
        response.raise_for_status()
        
        total_size = int(response.headers.get('content-length', 0))
        
        with open(local_path, 'wb') as f:
            downloaded = 0
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)
                    
                    # Log progress for large files
                    if total_size > 0 and downloaded % (1024 * 1024) == 0:  # Every MB
                        progress = (downloaded / total_size) * 100
                        self.logger.debug(f"Download progress: {progress:.1f}% ({format_file_size(downloaded)}/{format_file_size(total_size)})")
    
    def _validate_zip_file(self, file_path: Path) -> bool:
        """
        Validate that a ZIP file is complete and not corrupted.
        
        Args:
            file_path: Path to ZIP file to validate
            
        Returns:
            True if file is valid, False otherwise
        """
        try:
            import zipfile
            with zipfile.ZipFile(file_path, 'r') as zip_ref:
                # Test ZIP file integrity
                if zip_ref.testzip() is not None:
                    self.logger.warning(f"ZIP file has corrupted entries: {file_path}")
                    return False
                
                # Check if it contains shapefile components
                file_list = zip_ref.namelist()
                has_shp = any(f.endswith('.shp') for f in file_list)
                has_shx = any(f.endswith('.shx') for f in file_list)
                has_dbf = any(f.endswith('.dbf') for f in file_list)
                
                if not (has_shp and has_shx and has_dbf):
                    self.logger.warning(f"ZIP file missing required shapefile components: {file_path}")
                    return False
                
                self.logger.debug(f"ZIP file is valid and contains shapefile data: {file_path}")
                return True
                
        except Exception as e:
            self.logger.error(f"Failed to validate ZIP file {file_path}: {e}")
            return False
    
    def extract_tiger_data(self, zip_path: Path, extract_to: Optional[Path] = None) -> Optional[Path]:
        """
        Extract TIGER ZIP file to working directory.
        
        Args:
            zip_path: Path to ZIP file to extract
            extract_to: Directory to extract to (defaults to working directory)
            
        Returns:
            Path to extraction directory or None if failed
        """
        if extract_to is None:
            extract_to = Path("working")
        
        extract_to.mkdir(parents=True, exist_ok=True)
        
        self.logger.info(f"Extracting {zip_path} to {extract_to}")
        
        try:
            success = extract_zip_file(zip_path, extract_to)
            if success:
                self.logger.info(f"Extraction completed to {extract_to}")
                return extract_to
            else:
                self.logger.error(f"Extraction failed for {zip_path}")
                return None
        except Exception as e:
            self.logger.error(f"Failed to extract {zip_path}: {e}")
            return None
    
    def get_tiger_file_info(self, extract_dir: Path) -> Dict[str, List[Path]]:
        """
        Get information about extracted TIGER files.
        
        Args:
            extract_dir: Directory containing extracted files
            
        Returns:
            Dictionary mapping file types to lists of files
        """
        file_info = {
            'shapefiles': [],
            'metadata_files': []
        }
        
        if not extract_dir.exists():
            return file_info
        
        # Find shapefiles
        shapefiles = list(extract_dir.rglob("*.shp"))
        file_info['shapefiles'] = shapefiles
        
        # Find metadata files
        metadata_files = []
        for ext in ['.dbf', '.shx', '.prj', '.cpg']:
            metadata_files.extend(extract_dir.rglob(f"*{ext}"))
        file_info['metadata_files'] = metadata_files
        
        self.logger.info(f"Found {len(shapefiles)} shapefiles and {len(metadata_files)} metadata files in {extract_dir}")
        
        return file_info
