"""Ejecuta las pruebas con python test_convert.py."""
from tests import REPO_ROOT


if __name__ == "__main__":
    from tests.runner import main

    raise SystemExit(main(REPO_ROOT / "test_convert.py"))
