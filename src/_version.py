"""Módulo para obtener la versión del paquete."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("pyao-server")
except PackageNotFoundError:
    __version__ = "unknown"
