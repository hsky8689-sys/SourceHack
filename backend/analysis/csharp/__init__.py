"""The deep C# adapter."""
from analysis.csharp.extract import extract
from analysis.csharp.resolve import resolve

__all__ = ["extract", "resolve"]
