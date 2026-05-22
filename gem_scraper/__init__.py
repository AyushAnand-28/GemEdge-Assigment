# gem_scraper/__init__.py
# GeM Portal Web Scraping Pipeline
# Production-grade async scraper for Government e-Marketplace

__version__ = "1.0.0"
__author__  = "GemEdge Assignment"

from gem_scraper.scraper import GeMScraper
from gem_scraper.data_processor import DataProcessor
from gem_scraper.checkpoint import CheckpointManager

__all__ = ["GeMScraper", "DataProcessor", "CheckpointManager"]
