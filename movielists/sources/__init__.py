"""Registry of lists. Adding a list = one module here plus one entry below."""
from . import imax, wikipedia_3d

SOURCES = {source.key: source for source in (wikipedia_3d.SOURCE, imax.SOURCE)}
