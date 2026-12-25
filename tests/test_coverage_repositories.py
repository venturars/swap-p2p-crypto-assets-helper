"""Cobertura de los helpers genéricos de consulta del repositorio."""

from __future__ import annotations

from sqlalchemy.orm import Session

from crypto_manager.models import Asset
from crypto_manager.repositories.base import get_by_id, list_all


def _sembrar_activos(session: Session) -> list[Asset]:
    activos = [
        Asset(code="AAA", name="Activo A", asset_type="crypto", decimals=6),
        Asset(code="BBB", name="Activo B", asset_type="fiat", decimals=2),
        Asset(code="CCC", name="Activo C", asset_type="crypto", decimals=18),
    ]
    session.add_all(activos)
    session.flush()
    return activos


def test_get_by_id_devuelve_entidad_o_none(session: Session) -> None:
    activo = _sembrar_activos(session)[0]
    assert get_by_id(session, Asset, activo.id) is activo
    assert get_by_id(session, Asset, "id-inexistente") is None


def test_list_all_ignora_none_y_aplica_filtros(session: Session) -> None:
    _sembrar_activos(session)
    assert [a.code for a in list_all(session, Asset, asset_type=None)] == ["AAA", "BBB", "CCC"]
    assert [a.code for a in list_all(session, Asset, asset_type="crypto")] == ["AAA", "CCC"]
    assert [a.code for a in list_all(session, Asset, code="BBB")] == ["BBB"]


def test_list_all_ordena_y_pagina(session: Session) -> None:
    _sembrar_activos(session)
    assert [a.code for a in list_all(session, Asset, order_by=Asset.code.desc())] == [
        "CCC",
        "BBB",
        "AAA",
    ]
    assert [a.code for a in list_all(session, Asset, order_by=Asset.code, limit=2, offset=1)] == [
        "BBB",
        "CCC",
    ]
