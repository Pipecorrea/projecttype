"""PT-6 — input de la cascada directamente del store canónico (CONSULTAS_EBI).

Cierra el ciclo store→store del enriquecedor: en vez de partir de un CSV local
(`<BIP_DATA_DIR>/projecttype/*.csv`, legado), los proyectos se leen del store y se
proyectan al shape que espera la cascada L1→L2→L3:

==================  =======================================================
Columna cascada     Origen en CONSULTAS_EBI
==================  =======================================================
``Codigo BIP``      ``EBI_CODIGO`` (canónico del store: sin dígito verificador)
``NOMBRE``          ``EBI_NOMBRE``
``SECTOR``          ``SEC_CLAVE`` → nombre vía ``sni_commons.reference``
``SUBSECTOR``       ``SBS_CLAVE`` → nombre vía ``sni_commons.reference``
``descripción``     ``EBI_DESCRIPCION``
``justificacion_proyecto``  ``EBI_JUSTIFICACION``
``descriptor_1..3`` vacíos (no existen en EBI; la cascada los tolera)
==================  =======================================================

CONSULTAS_EBI trae una fila por (proyecto, solicitud): se deduplica a una fila
por proyecto quedándose con la solicitud más reciente (SOL_CLAVE máxima).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Collection
from pathlib import Path
from typing import Any

import polars as pl
from sni_commons.reference import descripcion_sector, descripcion_subsector, to_store_key

LOG = logging.getLogger(__name__)

_EBI_TABLE = "CONSULTAS_EBI"
_NEEDED_COLS = (
    "EBI_CODIGO",
    "SOL_CLAVE",
    "EBI_NOMBRE",
    "SEC_CLAVE",
    "SBS_CLAVE",
    "EBI_DESCRIPCION",
    "EBI_JUSTIFICACION",
)


def load_cascade_input_from_store(
    data_dir: str | Path | None = None,
    *,
    limit: int | None = None,
    bips: Collection[str] | None = None,
) -> pl.DataFrame:
    """Lee CONSULTAS_EBI del store y devuelve el input de la cascada.

    Args:
        data_dir: directorio del store; si es None usa ``BIP_DATA_DIR``.
        limit: si se indica, recorta a los primeros N proyectos (pilotos).
        bips: si se indica, filtra a estos códigos (clave de store, sin DV).
    """
    from sni_commons.store import abrir_store

    base = data_dir or os.environ.get("BIP_DATA_DIR")
    if not base:
        raise RuntimeError(
            "load_cascade_input_from_store requiere data_dir o la variable BIP_DATA_DIR."
        )
    # W4.RET-PT: abrir_store() usa PostgreSQL si hay conexión. Sin ella lanza
    # StoreError; no hay caída a DuckDB. Se piden solo las columnas de la cascada
    # y, con selección, solo esos BIP: CONSULTAS_EBI completa son ~490 mil filas.
    store = abrir_store(Path(base))
    try:
        df: pl.DataFrame = (
            _leer_ebi_por_codigos(store, {to_store_key(b) for b in bips})
            if bips is not None
            else store.read_polars(_EBI_TABLE, columns=list(_NEEDED_COLS))
        )
    except ValueError as exc:  # columnas que el store no tiene
        raise RuntimeError(
            f"CONSULTAS_EBI en el store no tiene las columnas {list(_NEEDED_COLS)} ({exc}). "
            f"¿Se cargó con `bip-data load --table ebi`?"
        ) from exc

    # Una fila por proyecto: la solicitud más reciente gana.
    df = (
        df.with_columns(pl.col("SOL_CLAVE").cast(pl.Int64, strict=False).alias("_sol"))
        .sort("_sol", descending=True, nulls_last=True)
        .unique(subset=["EBI_CODIGO"], keep="first")
        .drop("_sol")
    )

    out = df.select(
        pl.col("EBI_CODIGO").cast(pl.Utf8).str.strip_chars().alias("Codigo BIP"),
        pl.col("EBI_NOMBRE").cast(pl.Utf8).fill_null("").alias("NOMBRE"),
        pl.col("SEC_CLAVE")
        .cast(pl.Utf8)
        .map_elements(lambda c: descripcion_sector(c) or "", return_dtype=pl.Utf8)
        .alias("SECTOR"),
        pl.col("SBS_CLAVE")
        .cast(pl.Utf8)
        .map_elements(lambda c: descripcion_subsector(c) or "", return_dtype=pl.Utf8)
        .alias("SUBSECTOR"),
        pl.col("EBI_JUSTIFICACION").cast(pl.Utf8).fill_null("").alias("justificacion_proyecto"),
        pl.col("EBI_DESCRIPCION").cast(pl.Utf8).fill_null("").alias("descripción"),
        pl.lit("").alias("descriptor_1"),
        pl.lit("").alias("descriptor_2"),
        pl.lit("").alias("descriptor_3"),
    ).sort("Codigo BIP")

    if bips is not None:
        wanted = {to_store_key(b) for b in bips}
        present = set(out.get_column("Codigo BIP").to_list())
        missing = sorted(wanted - present)
        if missing:
            LOG.warning(
                "Selección: %d código(s) sin fila en CONSULTAS_EBI: %s",
                len(missing),
                ", ".join(missing[:10]) + ("…" if len(missing) > 10 else ""),
            )
        out = out.filter(
            pl.col("Codigo BIP").map_elements(to_store_key, return_dtype=pl.Utf8).is_in(wanted)
        )

    if limit is not None:
        out = out.head(limit)
    return out


#: Valores por consulta ``IN``: PostgreSQL admite hasta 65.535 parámetros por consulta.
_LOTE_IN = 10_000


def _leer_ebi_por_codigos(store: Any, codigos: set[str]) -> pl.DataFrame:
    """Columnas de la cascada de los ``codigos`` pedidos, leídas por lotes."""
    ordenados = sorted(codigos) or ["__ninguno__"]  # vacío: frame vacío con columnas
    partes: list[pl.DataFrame] = [
        store.read_polars(
            _EBI_TABLE,
            columns=list(_NEEDED_COLS),
            where={"EBI_CODIGO": ordenados[i : i + _LOTE_IN]},
        )
        for i in range(0, len(ordenados), _LOTE_IN)
    ]
    return pl.concat(partes, how="vertical") if len(partes) > 1 else partes[0]


def tabla_seleccion(seleccion_id: str) -> str:
    """Nombre ``sel_tipo_proyecto_<id>``. Acepta el id o el nombre ya completo."""
    prefijo = "sel_tipo_proyecto_"
    if seleccion_id.startswith(prefijo):
        return seleccion_id
    return f"{prefijo}{seleccion_id}"


def load_selection_bips(seleccion_id: str, data_dir: str | Path | None = None) -> list[str]:
    """Lee ``sel_tipo_proyecto_<id>`` del store y devuelve claves BIP canónicas."""
    from sni_commons.contracts import SEL_PROYECTOS_CONTRACT
    from sni_commons.store import StoreError, abrir_store

    base = data_dir or os.environ.get("BIP_DATA_DIR")
    if not base:
        raise RuntimeError("load_selection_bips requiere data_dir o la variable BIP_DATA_DIR.")
    tabla = tabla_seleccion(seleccion_id)
    store = abrir_store(Path(base))
    try:
        df = store.read_polars(tabla, only_present=True)
    except StoreError as exc:
        raise FileNotFoundError(
            f"No existe la selección '{tabla}' en el store. Publícala primero con "
            "snii seleccion-proyectos --destino tipo-proyecto --publish … y reintenta."
        ) from exc

    SEL_PROYECTOS_CONTRACT.validate(df.columns, source=f"store:{tabla}")
    if df.height == 0:
        raise ValueError(f"La selección '{tabla}' no tiene proyectos.")

    return [to_store_key(str(c)) for c in df.get_column("EBI_CODIGO").cast(pl.Utf8).to_list()]
