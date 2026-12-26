"""Resolve only the installation beside the existing Control Center.

Two layouts are supported: launcher/Server, or the named source Control Center
folder beside Server. No drive scan, historical install or default game path is
ever substituted for an existing but broken selected backend.
"""
from __future__ import annotations

import os
from pathlib import Path


SPLIT_LAUNCHER_NAMES = frozenset({"ARENA_SERVER_ONE_LUNCHER", "ARENA_SERVER_CONTROL_CENTER"})


def resolve_backend(root: Path | str, strict: bool = False) -> Path:
    root = Path(root).resolve()
    direct = root / "Server"
    backend = direct
    if not os.path.lexists(direct) and root.name.upper() in SPLIT_LAUNCHER_NAMES:
        sibling = root.parent / "Server"
        if (sibling / "app/main.py").is_file():
            backend = sibling
    if strict and not (backend / "app/main.py").is_file():
        raise RuntimeError("Не знайдено backend вибраної установки: " + str(backend / "app/main.py")
                           + ". Відновіть цей каталог; іншу установку автоматично не вибрано.")
    return backend


def confirm_backend(root: Path | str, expected: Path | str | None = None, strict: bool = True) -> Path:
    backend = resolve_backend(root, strict=strict)
    if expected and Path(expected).resolve() != backend.resolve():
        raise RuntimeError("Каталог backend змінився між панеллю та runner. Запуск скасовано: "
                           + str(backend) + ". Повторіть START після перевірки вибраної установки.")
    return backend


def resolve_backend_python(root: Path | str, backend: Path | str | None = None) -> Path:
    root = Path(root).resolve()
    selected_backend = resolve_backend(root) if backend is None else Path(backend).absolute()
    if selected_backend.resolve() != resolve_backend(root).resolve():
        raise RuntimeError("Python запитано для іншого backend, ніж вибрано для цієї панелі.")
    installation = selected_backend.parent
    candidates = [selected_backend / ".venv/Scripts/python.exe",
                  selected_backend / "venv/Scripts/python.exe",
                  installation / "Server.venv/Scripts/python.exe",
                  installation / ".codex-venv/Scripts/python.exe",
                  installation / ".venv/Scripts/python.exe",
                  installation / "venv/Scripts/python.exe",
                  selected_backend / ".venv-baseline/Scripts/python.exe",
                  root / "runtime/python/python.exe",
                  installation / ".venv/bin/python", installation / ".codex-venv/bin/python"]
    if root != installation:
        candidates.extend([root / ".codex-venv/Scripts/python.exe", root / ".venv/Scripts/python.exe",
                           root / "venv/Scripts/python.exe", root / ".venv/bin/python",
                           root / ".codex-venv/bin/python"])
    for candidate in candidates:
        if candidate.is_file():
            # Selection does not execute or repair interpreters. A broken first
            # existing venv is reported by the normal dependency stage.
            return candidate
    raise RuntimeError("Не знайдено Python вибраного backend: " + str(selected_backend)
                       + ". Перевірте Server/.venv або Server.venv; іншу установку автоматично не вибрано.")
