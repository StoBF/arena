"""Open the desktop UI; its lifecycle resolves the installed backend Python."""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from server_control.installation import confirm_backend


def main():
    backend = confirm_backend(ROOT, os.environ.get("ARENA_CONTROL_BACKEND_ROOT"))
    # The BAT has selected the panel's Python (bundled Qt runtime when present).
    # Do not replace it with a backend venv which may intentionally omit Qt.
    python = Path(sys.executable).resolve()
    if not python.is_file():
        print('ARENA: не знайдено Python панелі. Відновіть runtime/python.')
        return 11
    print(f'ARENA backend: {backend}; GUI Python: {python}', flush=True)
    env = os.environ.copy()
    env['PYTHONUTF8'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['ARENA_CONTROL_BACKEND_ROOT'] = str(backend)
    # Keep BAT around until a clean GUI exit, so startup errors remain visible.
    # Opening the panel is read-only. The operator's one START owns the entire
    # PostgreSQL -> installed app startup/SQL admission -> readiness pipeline.
    return subprocess.call([str(python), '-B', '-m', 'scripts.server_control.gui', '--diagnostics-only'], cwd=str(ROOT), env=env)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    sys.exit(main())
