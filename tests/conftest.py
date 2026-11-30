"""Fixtures compartidas de la suite."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _sin_postgres_del_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    """La suite no depende del PostgreSQL del equipo (W3.PT).

    ``abrir_store()`` elige PostgreSQL si ve ``PGHOST`` (o ``BIP_STORE_BACKEND``). Las
    pruebas usan stores DuckDB temporales; las de PostgreSQL lo piden explícitamente.
    """
    for clave in list(os.environ):
        if clave.startswith("PG") or clave == "BIP_STORE_BACKEND":
            monkeypatch.delenv(clave, raising=False)
