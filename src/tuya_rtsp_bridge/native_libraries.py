"""Locate Homebrew libraries for GI without changing the user's shell environment."""

import os
import shutil
import sys
from pathlib import Path


def homebrew_prefixes() -> list[Path]:
    prefixes = []
    if os.environ.get("HOMEBREW_PREFIX"):
        prefixes.append(Path(os.environ["HOMEBREW_PREFIX"]))
    brew = shutil.which("brew")
    if brew:
        prefixes.append(Path(brew).parent.parent)
    prefixes.extend((Path("/opt/homebrew"), Path("/usr/local")))
    return list(dict.fromkeys(prefixes))


def configure_gi(gi) -> str | None:
    """Configure GI's own loader before importing any native namespaces on macOS."""
    if sys.platform != "darwin":
        return None
    for prefix in homebrew_prefixes():
        library = prefix / "lib"
        if not (library / "libgobject-2.0.0.dylib").is_file():
            continue
        repository = gi.Repository.get_default()
        repository.prepend_library_path(str(library))
        typelibs = library / "girepository-1.0"
        if typelibs.is_dir():
            repository.prepend_search_path(str(typelibs))
        return str(library)
    return None
