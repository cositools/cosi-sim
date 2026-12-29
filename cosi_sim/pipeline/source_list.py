"""Source paths that can be simulated: the master source list, plus the DC5 list if DC5 is installed."""

import ast
import os

# The DC5 sources are not part of this repository. When they are installed in
# Source_Library/DC5, their paths are listed in this file (same format as the master list):
DC5_LIST = os.path.join("DC5", "source_list.txt")


def read_source_list(library):
    """Return the list of source paths available in a Source_Library directory."""
    sources = _read_list(os.path.join(library, "master_source_list.txt"))
    dc5_list = os.path.join(library, DC5_LIST)
    if os.path.isfile(dc5_list):
        sources = sources + _read_list(dc5_list)
    return sources


def _read_list(path):
    with open(path) as f:
        return ast.literal_eval(f.read())
