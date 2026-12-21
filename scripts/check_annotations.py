"""Exige anotaciones en los mismos archivos que revisa ty, incluidas las utilidades."""

import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Ejecuta las reglas de anotaciones sin las exclusiones generales de Ruff.

    Returns:
        Código de salida de Ruff.
    """
    with (ROOT / "pyproject.toml").open("rb") as config:
        tools = tomllib.load(config)["tool"]
    return subprocess.run(
        [
            "ruff",
            "check",
            "--isolated",
            "--target-version",
            tools["ruff"]["target-version"],
            "--select",
            "ANN",
            "--ignore",
            "ANN401",
            *tools["ty"]["src"]["include"],
        ],
        cwd=ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
