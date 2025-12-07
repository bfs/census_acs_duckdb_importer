"""
Tests for the CensusDataDownloader module.
"""

import pytest
from unittest.mock import Mock, patch
from pathlib import Path

from src.downloader import CensusDataDownloader


class TestCensusDataDownloader:
    """Test cases for CensusDataDownloader."""
    
    def setup_method(self):
        """Set up test fixtures."""
        self.downloader = CensusDataDownloader()
    
    def test_build_data_url(self):
        """Test URL building for different years."""
        url_2023 = self.downloader._build_data_url(2023)
        expected_2023 = "https://www2.census.gov/programs-surveys/acs/summary_file/2023/table-based-SF/data/5YRData/5YRData.zip"
        assert url_2023 == expected_2023
        
        url_2021 = self.downloader._build_data_url(2021)
        expected_2021 = "https://www2.census.gov/programs-surveys/acs/summary_file/2021/table-based-SF/data/5YRData/5YRData.zip"
        assert url_2021 == expected_2021
    
    @patch('src.downloader.requests.Session')
    def test_check_url_exists_success(self, mock_session):
        """Test successful URL existence check."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_session.return_value.head.return_value = mock_response
        
        exists = self.downloader._check_url_exists("https://example.com/test.zip")
        assert exists is True
    
    @patch('src.downloader.requests.Session')
    def test_check_url_exists_not_found(self, mock_session):
        """Test URL existence check for non-existent file."""
        mock_response = Mock()
        mock_response.status_code = 404
        mock_session.return_value.head.return_value = mock_response
        
        exists = self.downloader._check_url_exists("https://example.com/missing.zip")
        assert exists is False
    
    @patch('src.downloader.requests.Session')
    def test_check_url_exists_network_error(self, mock_session):
        """Test URL existence check with network error."""
        mock_session.return_value.head.side_effect = Exception("Network error")
        
        exists = self.downloader._check_url_exists("https://example.com/error.zip")
        assert exists is False
    
    @patch.object(CensusDataDownloader, '_check_url_exists')
    def test_find_latest_acs_year_success(self, mock_check_url):
        """Test finding latest ACS year successfully."""
        # Mock responses: 2025, 2024 not found, 2023 found
        def mock_check(url):
            if '2023' in url:
                return True
            return False
        
        mock_check_url.side_effect = mock_check
        
        latest_year = self.downloader.find_latest_acs_year(start_year=2025)
        assert latest_year == 2023
    
    @patch.object(CensusDataDownloader, '_check_url_exists')
    def test_find_latest_acs_year_not_found(self, mock_check_url):
        """Test finding latest ACS year when none available."""
        mock_check_url.return_value = False
        
        latest_year = self.downloader.find_latest_acs_year(start_year=2025)
        assert latest_year is None
    
    @patch.object(CensusDataDownloader, 'find_latest_acs_year')
    @patch.object(CensusDataDownloader, 'get_data_url')
    def test_download_acs_data_with_year(self, mock_get_url, mock_find_year):
        """Test downloading ACS data with specific year."""
        mock_get_url.return_value = "https://example.com/test.zip"
        
        # Mock the download_file function
        with patch('src.downloader.download_file') as mock_download:
            mock_download.return_value = True
            
            # Mock file path
            with patch('src.downloader.Path') as mock_path:
                mock_file = Mock()
                mock_file.stat.return_value.st_size = 1024 * 1024  # 1MB
                mock_path.return_value = mock_file
                
                result = self.downloader.download_acs_data(year=2023)
                assert result is not None
    
    def test_get_data_url(self):
        """Test getting data URL for specific year."""
        url = self.downloader.get_data_url(2023)
        expected = "https://www2.census.gov/programs-surveys/acs/summary_file/2023/table-based-SF/data/5YRData/5YRData.zip"
        assert url == expected


def test_integration_find_latest_year():
    """Integration test to find latest ACS year (requires internet)."""
    downloader = CensusDataDownloader()
    latest_year = downloader.find_latest_acs_year()
    
    # Should find a year between 2010 and current year
    assert latest_year is not None
    assert 2010 <= latest_year <= 2025
    
    # Should be able to build URL for found year
    url = downloader.get_data_url(latest_year)
    assert url.startswith("https://www2.census.gov/programs-surveys/acs/summary_file/")
    assert url.endswith("/5YRData.zip")


if __name__ == "__main__":
    pytest.main([__file__])


