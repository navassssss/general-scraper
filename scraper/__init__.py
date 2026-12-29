"""General-purpose, polite web scraper."""
from .core import Scraper, ScrapeConfig
from .export import to_json, to_csv

__all__ = ["Scraper", "ScrapeConfig", "to_json", "to_csv"]
__version__ = "1.0.0"
