"""Open Instagram API: a self-hosted Instagram API for personal accounts (no Business account needed)."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("open-instagram-api")
except PackageNotFoundError:      # run straight from a source folder, not installed
    __version__ = "0.0.0"
