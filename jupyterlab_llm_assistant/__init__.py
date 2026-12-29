"""Compatibility import for installations using the original distribution name."""

from ._version import __version__
from .serverextension import load_jupyter_server_extension

__all__ = ["__version__", "load_jupyter_server_extension"]
