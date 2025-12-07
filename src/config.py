"""
Configuration module for shared settings across the application.
"""

import tomllib
from pathlib import Path
from typing import Dict, Set


def load_tiger_levels() -> Dict:
    """
    Load TIGER levels configuration from TOML file.
    
    Returns:
        Dictionary containing the TIGER levels configuration
    """
    config_path = Path("config/tiger_levels.toml")
    
    if not config_path.exists():
        return {}
    
    try:
        with open(config_path, 'rb') as f:
            config = tomllib.load(f)
        return config
    except Exception as e:
        print(f"Failed to load TIGER levels config: {e}")
        return {}


def get_enabled_tiger_level_codes() -> Set[str]:
    """
    Get the set of enabled TIGER level codes from the configuration.
    
    Returns:
        Set of enabled TIGER level codes (e.g., {"040", "050", "140"})
    """
    config = load_tiger_levels()
    enabled_codes = set()
    
    for level_name, level_data in config.items():
        if isinstance(level_data, dict) and 'code' in level_data:
            enabled_codes.add(level_data['code'])
    
    return enabled_codes



