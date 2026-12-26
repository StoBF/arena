"""Import the selected environment without shell quoting or application/database imports."""
from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import sys


MODULES = {
    "PySide6": ("PySide6.QtWidgets", "PySide6", "PySide6==6.10.3"),
    "psutil": ("psutil", "psutil", "psutil==7.2.2"),
    "uvicorn": ("uvicorn", "uvicorn", None),
    "fastapi": ("fastapi", "fastapi", None),
    "sqlalchemy": ("sqlalchemy", "SQLAlchemy", None),
    "sqlalchemy.ext.asyncio": ("sqlalchemy.ext.asyncio", "SQLAlchemy", None),
    "greenlet": ("greenlet", "greenlet", None),
    "alembic": ("alembic", "alembic", None),
    "dotenv": ("dotenv", "python-dotenv", None),
    "asyncpg": ("asyncpg", "asyncpg", None),
    "psycopg2": ("psycopg2", "psycopg2-binary", None),
}


def verify(*, python_only=False) -> tuple[dict, int]:
    report = {"python": sys.executable, "version": sys.version.split()[0], "status": "ok",
              "checks": [], "missing_gui_requirements": []}
    if sys.version_info < (3, 10):
        report.update(status="unsupported_python", message="Потрібен Python 3.10 або новіший.")
        return report, 23
    if python_only:
        return report, 0
    codes = []
    for name, (module, distribution, requirement) in MODULES.items():
        check = {"module": name, "import": module, "status": "ok"}
        try:
            importlib.import_module(module)
            try:
                check["version"] = importlib.metadata.version(distribution)
            except importlib.metadata.PackageNotFoundError:
                check["version"] = "unknown"
        except ModuleNotFoundError as exc:
            missing = exc.name == name
            check.update(status="missing" if missing else "import_error", error_type=type(exc).__name__,
                         message=str(exc), missing_module=exc.name)
            codes.append(20 if missing else 22)
            if missing and requirement:
                report["missing_gui_requirements"].append(requirement)
        except SyntaxError as exc:
            check.update(status="syntax_error", error_type=type(exc).__name__, message=str(exc))
            codes.append(21)
        except Exception as exc:
            check.update(status="import_error", error_type=type(exc).__name__, message=str(exc))
            codes.append(22)
        report["checks"].append(check)
    code = 21 if 21 in codes else 22 if 22 in codes else 20 if codes else 0
    report["status"] = {0: "ok", 20: "missing_dependencies", 21: "syntax_error", 22: "import_error"}[code]
    return report, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-only", action="store_true")
    args = parser.parse_args(argv)
    report, code = verify(python_only=args.python_only)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
