"""Point d'entrée : ``python -m cafoui`` (options : ``--diagnostic``, ``--version``)."""

import sys

MISSING_QGIS = """Cafoui ne trouve pas les bibliothèques Python de QGIS ({error}).

- Windows : lancez Cafoui avec « lancer_cafoui.bat » (double-clic), ou depuis
  l'« OSGeo4W Shell ».
- Linux : installez les paquets python3-qgis et qgis-providers.

QGIS 3.40 LTR ou plus récent est nécessaire."""


def run() -> int:
    try:
        from cafoui.app import main
    except ImportError as error:
        if "qgis" not in str(error).lower():
            raise
        print(MISSING_QGIS.format(error=error), file=sys.stderr)
        return 2
    return main()


if __name__ == "__main__":
    sys.exit(run())
