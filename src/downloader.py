"""
Data downloader for Census ACS DuckDB Importer.

Handles downloading and extracting ACS data files from Census.gov.
"""

import os
import zipfile
import requests
from pathlib import Path
from typing import Optional, Tuple, Dict, List
import logging
from urllib.parse import urljoin, urlparse
import time
from datetime import datetime
from tqdm import tqdm

from config.settings import settings
from .utils import setup_logging, retry_on_failure, format_file_size, safe_filename, extract_zip_file

logger = logging.getLogger(__name__)

# User agent for requests
USER_AGENT = 'Census-ACS-DuckDB-Importer/1.0'


class CensusDataDownloader:
    """Handles downloading of Census ACS data using the new backwards-probing approach."""
    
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
    
    def _build_data_url(self, year: int) -> str:
        """
        Build the URL for ACS data based on the new pattern.
        
        Args:
            year: Year to build URL for
            
        Returns:
            Complete URL for the ACS data file
        """
        base_url = "https://www2.census.gov/programs-surveys/acs/summary_file"
        return f"{base_url}/{year}/table-based-SF/data/5YRData/5YRData.zip"
    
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
    
    def find_latest_acs_year(self, start_year: Optional[int] = None) -> Optional[int]:
        """
        Find the latest available ACS year by working backwards from current year.
        
        Args:
            start_year: Year to start checking from (defaults to current year)
            
        Returns:
            Latest available year or None if not found
        """
        if start_year is None:
            start_year = datetime.now().year
        
        self.logger.info(f"Starting backwards search for ACS data from year {start_year}")
        
        # Work backwards from start_year, checking each year
        for year in range(start_year, 2010, -1):  # Go back to 2010 as reasonable limit
            url = self._build_data_url(year)
            self.logger.info(f"Checking year {year}: {url}")
            
            if self._check_url_exists(url):
                self.logger.info(f"Found latest ACS data for year {year}")
                return year
            else:
                self.logger.debug(f"No data found for year {year}")
        
        self.logger.error("No ACS data found in any year from 2010 to present")
        return None
    
    def get_data_url(self, year: int) -> str:
        """
        Get the URL for the ACS data file for a specific year.
        
        Args:
            year: Year to get data for
            
        Returns:
            URL to the data file
        """
        return self._build_data_url(year)
    
    def download_acs_data(self, year: Optional[int] = None) -> Optional[Path]:
        """
        Download the latest ACS data or data for a specific year.
        
        Args:
            year: Specific year to download (None for latest)
            
        Returns:
            Path to downloaded file or None if failed
        """
        try:
            # Determine year to download
            if year is None:
                year = self.find_latest_acs_year()
                if year is None:
                    self.logger.error("Could not determine latest ACS year")
                    return None
            
            self.logger.info(f"Downloading ACS data for year {year}")
            
            # Get the data URL
            data_url = self.get_data_url(year)
            
            # Create download directory
            download_dir = Path("working") / f"acs_{year}"
            download_dir.mkdir(parents=True, exist_ok=True)
            
            # Determine local filename
            filename = safe_filename(f"acs_{year}_5yr_data.zip")
            local_path = download_dir / filename
            
            # Check if file already exists and is complete
            if local_path.exists():
                file_size = local_path.stat().st_size
                self.logger.info(f"File already exists: {local_path} ({format_file_size(file_size)})")
                
                # Validate ZIP file integrity
                try:
                    import zipfile
                    with zipfile.ZipFile(local_path, 'r') as zip_ref:
                        # Test the ZIP file integrity
                        if zip_ref.testzip() is None:
                            self.logger.info("ZIP file is valid and complete")
                            return local_path
                        else:
                            self.logger.warning("ZIP file is corrupted, will re-download")
                except zipfile.BadZipFile:
                    self.logger.warning("File is not a valid ZIP file, will re-download")
                except Exception as e:
                    self.logger.warning(f"Error validating ZIP file: {e}, will re-download")
                
                # Remove the invalid/corrupted file
                local_path.unlink()
                self.logger.info("Removed invalid file")
            
            # Download the file
            self.logger.info(f"Downloading from {data_url}")
            self.logger.info(f"Local path: {local_path}")
            
            # Use the session with SSL verification disabled
            try:
                response = self.session.get(
                    data_url,
                    timeout=300,  # 5 minute timeout
                    stream=True
                )
                response.raise_for_status()
                
                total_size = int(response.headers.get('content-length', 0))
                downloaded_size = 0
                
                self.logger.info(f"Starting download of {format_file_size(total_size) if total_size > 0 else 'unknown size'}")
                
                with open(local_path, 'wb') as f:
                    with tqdm(total=total_size, unit='B', unit_scale=True, desc=f"Downloading {year} ACS data") as pbar:
                        for chunk in response.iter_content(chunk_size=8192):
                            if chunk:
                                f.write(chunk)
                                downloaded_size += len(chunk)
                                pbar.update(len(chunk))
                
                success = True
                
            except Exception as e:
                self.logger.error(f"Download failed: {e}")
                success = False
            
            if success:
                file_size = get_file_size_mb(local_path)
                self.logger.info(f"Download completed: {format_file_size(local_path.stat().st_size)}")
                
                # Download additional required files
                self._download_additional_files(year, download_dir)
                
                return local_path
            else:
                self.logger.error("Download failed")
                return None
                
        except Exception as e:
            self.logger.error(f"Failed to download ACS data: {e}")
            return None
    
    def extract_acs_data(self, zip_path: Path, extract_dir: Optional[Path] = None) -> Optional[Path]:
        """
        Extract downloaded ACS data to a clean working directory.
        
        Args:
            zip_path: Path to the ZIP file
            extract_dir: Directory to extract to (default: working directory)
            
        Returns:
            Path to extracted directory or None if failed
        """
        try:
            # Create working directory
            if extract_dir is None:
                extract_dir = Path("working")
            extract_dir.mkdir(exist_ok=True, parents=True)
            
            self.logger.info(f"Extracting {zip_path} to {extract_dir}")
            
            # Extract to a temporary location first
            temp_extract_dir = extract_dir / "temp"
            temp_extract_dir.mkdir(exist_ok=True)
            
            success = extract_zip_file(zip_path, temp_extract_dir)
            
            if success:
                # Find the 5YRData directory and move its contents to the working directory
                data_dir = None
                for path in temp_extract_dir.rglob("5YRData"):
                    if path.is_dir():
                        data_dir = path
                        break
                
                if data_dir:
                    # Move all .dat files to the working directory
                    for dat_file in data_dir.glob("*.dat"):
                        target_file = extract_dir / dat_file.name
                        dat_file.rename(target_file)
                        self.logger.debug(f"Moved {dat_file.name} to working directory")
                    
                    # Clean up temp directory
                    import shutil
                    shutil.rmtree(temp_extract_dir)
                    
                    self.logger.info(f"Extraction completed to {extract_dir}")
                    return extract_dir
                else:
                    self.logger.error("Could not find 5YRData directory in extracted files")
                    return None
            else:
                self.logger.error("Extraction failed")
                return None
                
        except Exception as e:
            self.logger.error(f"Failed to extract ACS data: {e}")
            return None
    
    def get_acs_file_info(self, extract_dir: Path) -> Dict[str, List[Path]]:
        """
        Get information about extracted ACS files.
        
        Args:
            extract_dir: Directory containing extracted files
            
        Returns:
            Dictionary mapping file types to lists of file paths
        """
        file_info = {}
        
        try:
            # Look for common ACS file patterns
            patterns = {
                'data_files': '*.dat',
                'sequence_files': '*.seq',
                'geography_files': '*.geo',
                'summary_files': '*.sum',
                'metadata_files': '*.txt',
                'documentation': '*.pdf',
                'csv_files': '*.csv',
                'zip_files': '*.zip'
            }
            
            for file_type, pattern in patterns.items():
                files = list(extract_dir.rglob(pattern))
                if files:
                    file_info[file_type] = files
            
            self.logger.info(f"Found {len(file_info)} file types in {extract_dir}")
            for file_type, files in file_info.items():
                self.logger.info(f"  {file_type}: {len(files)} files")
            
            return file_info
            
        except Exception as e:
            self.logger.error(f"Failed to get ACS file info: {e}")
            return {}
    
    def _download_additional_files(self, year: int, data_dir: Path) -> None:
        """
        Download additional required files (geography file and table shells).
        
        Args:
            year: Year to download
            data_dir: Directory to save files
        """
        try:
            # Download geography file
            geo_url = f"https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF/documentation/Geos{year}5YR.txt"
            geo_path = data_dir / "geography.txt"
            
            if not geo_path.exists():
                self.logger.info(f"Downloading geography file for year {year}")
                self._download_file_simple(geo_url, geo_path)
            else:
                self.logger.info("Geography file already exists: geography.txt")
            
            # Download table shells file
            shells_url = f"https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF/documentation/ACS{year}5YR_Table_Shells.txt"
            shells_path = data_dir / "table_shells.txt"
            
            if not shells_path.exists():
                self.logger.info(f"Downloading table shells file for year {year}")
                self._download_file_simple(shells_url, shells_path)
            else:
                self.logger.info("Table shells file already exists: table_shells.txt")
                
        except Exception as e:
            self.logger.error(f"Failed to download additional files: {e}")
    
    def _download_file_simple(self, url: str, local_path: Path) -> bool:
        """
        Download a file with simple progress tracking.
        
        Args:
            url: URL to download from
            local_path: Local path to save to
            
        Returns:
            True if successful, False otherwise
        """
        try:
            response = self.session.get(url, timeout=300, stream=True)  # 5 minute timeout
            response.raise_for_status()
            
            total_size = int(response.headers.get('content-length', 0))
            
            with open(local_path, 'wb') as f:
                with tqdm(total=total_size, unit='B', unit_scale=True, desc=f"Downloading {local_path.name}") as pbar:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                            pbar.update(len(chunk))
            
            self.logger.info(f"Downloaded: {local_path.name}")
            return True
            
        except Exception as e:
            self.logger.error(f"Failed to download {local_path.name}: {e}")
            return False
    
    def download_and_extract(self, year: Optional[int] = None) -> Tuple[Optional[Path], Optional[Path]]:
        """
        Download and extract ACS data in one operation.
        
        Args:
            year: Specific year to download (None for latest)
            
        Returns:
            Tuple of (zip_path, extract_dir) or (None, None) if failed
        """
        try:
            # Download the data
            zip_path = self.download_acs_data(year)
            if not zip_path:
                return None, None
            
            # Extract the data
            extract_dir = self.extract_acs_data(zip_path)
            if not extract_dir:
                return zip_path, None
            
            # Download additional files to the working directory
            if year is None:
                year = self.find_latest_acs_year()
            if year:
                self._download_additional_files(year, extract_dir)
            
            return zip_path, extract_dir
            
        except Exception as e:
            self.logger.error(f"Failed to download and extract ACS data: {e}")
            return None, None
    
    def cleanup_downloads(self, keep_extracted: bool = True) -> None:
        """
        Clean up downloaded files.
        
        Args:
            keep_extracted: Whether to keep extracted files
        """
        try:
            temp_dir = settings.processing.temp_dir
            
            # Remove ZIP files
            for zip_file in temp_dir.rglob("*.zip"):
                zip_file.unlink()
                self.logger.info(f"Removed ZIP file: {zip_file}")
            
            # Remove extracted directories if requested
            if not keep_extracted:
                for extract_dir in temp_dir.glob("acs_*"):
                    if extract_dir.is_dir():
                        import shutil
                        shutil.rmtree(extract_dir)
                        self.logger.info(f"Removed extracted directory: {extract_dir}")
            
        except Exception as e:
            self.logger.warning(f"Failed to cleanup downloads: {e}")


def main():
    """Main function for testing the downloader."""
    downloader = CensusDataDownloader()
    
    # Find latest year
    latest_year = downloader.find_latest_acs_year()
    print(f"Latest available ACS year: {latest_year}")
    
    if latest_year:
        # Download and extract
        zip_path, extract_dir = downloader.download_and_extract(latest_year)
        
        if extract_dir:
            # Get file info
            file_info = downloader.get_acs_file_info(extract_dir)
            print(f"Extracted files: {file_info}")


if __name__ == "__main__":
    main()
