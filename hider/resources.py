"""Where Hider finds its shipped templates and where it writes local state.

Two layouts are supported, and nothing else in the package should compute a
path from ``__file__``:

* A source checkout (``pyproject.toml`` and ``templates/`` next to the
  package). Templates are read from ``templates/`` and state goes to the
  repository's gitignored ``out/`` and ``hider.local.json``, exactly as the
  tests, the eval and the README expect.
* An installed wheel (``pip install hider-gateway``). The templates ship
  inside the package as ``hider/templates/`` (mapped by ``pyproject.toml``),
  and state goes under ``~/.hider``. ``site-packages`` is never written to.

``HIDER_HOME`` moves the state directory in either layout (the container
image sets it to a volume). It is read once, at import.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
_ROOT = PACKAGE.parent

#: True when running from a source checkout rather than an installed wheel.
CHECKOUT = (_ROOT / "pyproject.toml").is_file() and (_ROOT / "templates").is_dir()

#: Directory holding ``out/`` and ``hider.local.json``.
HOME = Path(os.environ["HIDER_HOME"]).expanduser() if os.environ.get("HIDER_HOME") \
    else (_ROOT if CHECKOUT else Path.home() / ".hider")

#: Generated reports, vaults, case files: never committed, never shipped.
OUT = HOME / "out"

#: Directory of the shipped JSON templates (placeholders only, no values).
TEMPLATES = _ROOT / "templates" if CHECKOUT else PACKAGE / "templates"


def template(name: str) -> Path:
    """Path of a shipped template file, e.g. ``template("support_bundle.json")``."""
    return TEMPLATES / name
