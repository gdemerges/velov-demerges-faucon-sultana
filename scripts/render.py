"""Remplace les ${VARIABLES} d'un gabarit JSON, comme envsubst, mais en échouant si l'une est vide.

envsubst n'existe ni dans Git Bash (Windows) ni sur macOS sans gettext ; et il remplace une
variable absente par une chaîne vide sans rien dire, ce qui donne un ARN invalide qu'on ne
découvre qu'au démarrage de la tâche.

    python scripts/render.py deploy/ecs/taskdef.json > /tmp/td.json
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

PATTERN = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")


def render(text: str, env: dict[str, str]) -> str:
    missing = sorted({name for name in PATTERN.findall(text) if not env.get(name)})
    if missing:
        raise SystemExit(f"Variables vides ou absentes : {', '.join(missing)} (sourcer deploy/env.sh ?)")
    return PATTERN.sub(lambda m: env[m.group(1)], text)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage : python scripts/render.py <gabarit.json>")
    out = render(Path(sys.argv[1]).read_text(encoding="utf-8"), dict(os.environ))
    json.loads(out)  # un gabarit rendu doit rester du JSON valide
    sys.stdout.write(out)


if __name__ == "__main__":
    main()
