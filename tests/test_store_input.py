"""PT-6: input de la cascada desde el store (CONSULTAS_EBI sintético)."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import pytest


def _seed_store(base: Path) -> None:
    from sni_commons.store import abrir_store

    df = pl.DataFrame(
        {
            # 30069417 con dos solicitudes: debe ganar la más reciente (20)
            "EBI_CODIGO": ["30069417", "30069417", "40000001"],
            "SOL_CLAVE": ["10", "20", "5"],
            "EBI_NOMBRE": [
                "REPOSICION POSTA VIEJA",
                "REPOSICION POSTA NUEVA",
                "CONSTRUCCION RUTA X",
            ],
            "SEC_CLAVE": ["10", "10", "6"],
            "SBS_CLAVE": ["1061", "1061", "1061"],
            "EBI_DESCRIPCION": ["desc vieja", "desc nueva", "desc ruta"],
            "EBI_JUSTIFICACION": [None, "justif", "j2"],
        }
    )
    abrir_store(base, backend="duckdb").upsert_dataframe(
        "CONSULTAS_EBI", df, key_cols=["EBI_CODIGO", "SOL_CLAVE"], writer="test"
    )


class TestStoreInput(unittest.TestCase):
    def test_mapea_dedup_y_nombres(self) -> None:
        from projecttype.store_input import load_cascade_input_from_store

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            _seed_store(base)
            out = load_cascade_input_from_store(base)

        self.assertEqual(out.height, 2)  # dedupe por proyecto
        row = out.filter(pl.col("Codigo BIP") == "30069417").row(0, named=True)
        self.assertEqual(row["NOMBRE"], "REPOSICION POSTA NUEVA")  # SOL_CLAVE 20 gana
        self.assertEqual(row["SECTOR"], "SALUD")  # SEC_CLAVE 10 → nombre
        self.assertEqual(row["SUBSECTOR"], "AGRICULTURA")  # SBS_CLAVE 1061 → nombre
        self.assertEqual(row["justificacion_proyecto"], "justif")
        self.assertEqual(row["descripción"], "desc nueva")
        self.assertEqual(row["descriptor_1"], "")
        # columnas exactas que la cascada espera
        self.assertEqual(
            out.columns,
            [
                "Codigo BIP",
                "NOMBRE",
                "SECTOR",
                "SUBSECTOR",
                "justificacion_proyecto",
                "descripción",
                "descriptor_1",
                "descriptor_2",
                "descriptor_3",
            ],
        )

    def test_limit(self) -> None:
        from projecttype.store_input import load_cascade_input_from_store

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            _seed_store(base)
            out = load_cascade_input_from_store(base, limit=1)
        self.assertEqual(out.height, 1)

    def test_sin_data_dir_error_claro(self) -> None:
        import os

        from projecttype.store_input import load_cascade_input_from_store

        old = os.environ.pop("BIP_DATA_DIR", None)
        try:
            with self.assertRaises(RuntimeError):
                load_cascade_input_from_store(None)
        finally:
            if old is not None:
                os.environ["BIP_DATA_DIR"] = old


if __name__ == "__main__":
    unittest.main()


def test_con_seleccion_lee_solo_columnas_y_bip_pedidos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W3.PT: en PostgreSQL CONSULTAS_EBI completa son ~490 mil filas y 100+ columnas.

    Con ``bips`` la lectura baja al store por lotes (``where``) y pide solo las columnas
    de la cascada; el resultado no cambia.
    """
    from sni_commons.store import BipDataStore

    import projecttype.store_input as si

    _seed_store(tmp_path)
    lecturas: list[tuple[object, object]] = []
    original = BipDataStore.read_polars

    def espia(self: BipDataStore, table: str, **kw: object) -> pl.DataFrame:
        lecturas.append((kw.get("columns"), kw.get("where")))
        return original(self, table, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(BipDataStore, "read_polars", espia)
    monkeypatch.setattr(si, "_LOTE_IN", 1)
    out = si.load_cascade_input_from_store(tmp_path, bips=["30069417-0", "40000001"])

    assert sorted(out.get_column("Codigo BIP").to_list()) == ["30069417", "40000001"]
    assert out.filter(pl.col("Codigo BIP") == "30069417")["NOMBRE"][0] == "REPOSICION POSTA NUEVA"
    assert len(lecturas) == 2  # un lote por BIP
    assert all(c == list(si._NEEDED_COLS) and w is not None for c, w in lecturas)


def test_seleccion_y_publicacion_abren_el_store_con_abrir_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El store lo elige ``abrir_store`` (PostgreSQL si está configurado), no DuckDB fijo."""
    from sni_commons.store import BipDataStore, abrir_store

    import projecttype.store_input as si

    _seed_store(tmp_path)
    real = abrir_store(tmp_path, backend="duckdb")
    abiertos: list[Path] = []

    def abrir(base_dir: Path | None = None, **_: object) -> BipDataStore:
        assert base_dir is not None
        abiertos.append(Path(base_dir))
        return real

    monkeypatch.setattr("sni_commons.store.abrir_store", abrir)
    si.load_cascade_input_from_store(tmp_path)
    assert abiertos == [tmp_path]


def test_sin_postgres_no_cae_al_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin PostgreSQL ni ``BIP_STORE_BACKEND``, no se crea el store DuckDB."""
    import os

    from sni_commons.store import StoreError

    from projecttype.store_input import load_cascade_input_from_store

    monkeypatch.delenv("BIP_STORE_BACKEND", raising=False)
    for clave in list(os.environ):
        if clave.startswith("PG"):
            monkeypatch.delenv(clave, raising=False)

    with pytest.raises(StoreError, match="PostgreSQL"):
        load_cascade_input_from_store(tmp_path)
    assert not (tmp_path / "bip_data.duckdb").exists()
