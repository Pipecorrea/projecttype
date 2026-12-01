"""Fixtures compartidas de la suite."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def _store_de_prueba(monkeypatch: pytest.MonkeyPatch) -> None:
    """La suite no usa el PostgreSQL del equipo.

    Pide DuckDB a propósito (``BIP_STORE_BACKEND=duckdb``) para los stores
    temporales. Sin esa variable y sin PostgreSQL, ``abrir_store()`` lanza
    ``StoreError`` y no crea ``bip_data.duckdb``.
    """
    for clave in list(os.environ):
        if clave.startswith("PG") or clave == "BIP_STORE_BACKEND":
            monkeypatch.delenv(clave, raising=False)
    monkeypatch.setenv("BIP_STORE_BACKEND", "duckdb")
