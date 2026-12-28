"""Enlaces de transferencia: alta, corrección, baja, candidatos, comisión y listado.

Cubre los escenarios 2, 3, 4, 9, 10, 11, 17 y 18 de la spec y los casos de borde CB-01 a CB-19
del servicio ``TransferLinkService``. Los tipos EUR/USD se fijan con ``instalar_tipos``; ninguna
prueba sale a la red (``sin_red`` lo impide).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    banco,
    bloquear_red,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    pata,
)
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, Counterparty, TransferLink, TransferLinkLeg
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    LinkLegInput,
    TransferLinkCreate,
    TransferLinkFilter,
)
from crypto_manager.operations.transfer_links import TransferLinkService, resolve_fee

JUNIO_10 = date(2026, 6, 10)
JUNIO_11 = date(2026, 6, 11)
JUNIO_12 = date(2026, 6, 12)


def _servicio(session: Session, settings: Settings) -> TransferLinkService:
    return TransferLinkService(session, settings)


def _codigo(exc: pytest.ExceptionInfo[DomainError]) -> str:
    return exc.value.code


def _auditoria(session: Session, action: str) -> list[AuditLog]:
    return list(
        session.scalars(
            select(AuditLog).where(
                AuditLog.entity_type == "transfer_link", AuditLog.action == action
            )
        ).all()
    )


def _p2p_usdc(session: Session, *, comision: str = "0", modo: str = "fixed_eur") -> Any:
    """Escenario 2: entrada bancaria de 100 EUR y salida de 100 USDC en USDC_BASE."""
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="100",
        direccion="outgoing",
    )
    session.commit()
    return enlace(
        entrada=pata("bank", entrada.id, "100.00"),
        salida=pata("chain", salida.id, "100"),
        comision=comision,
        modo=modo,
    )


# ----- escenarios de la spec -----------------------------------------------------------------


def test_p2p_eur_entrada_usdc_salida_calcula_beneficio(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    datos = _p2p_usdc(session)

    link = _servicio(session, settings).create_link(datos)

    assert link["status"] == "ok"
    assert link["eur_in"] == Decimal("100.00")
    assert link["eur_out"] == Decimal("92.59")
    assert link["profit_eur"] == Decimal("7.41")
    assert link["link_date"] == JUNIO_10
    assert link["counterparty_alias"] == "Ana"
    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert salida["fx_rate_eur_usd"] == Decimal("1.08")
    assert salida["fx_rate_date"] == JUNIO_10
    assert salida["fx_source"] == "frankfurter"
    assert salida["valuation_status"] == "ok"


def test_transferencia_propia_sin_contraparte_y_beneficio_cero(
    session: Session, settings: Settings
) -> None:
    salida = banco(session, dia=JUNIO_10, importe="500.00", direccion="outgoing")
    entrada = efectivo(session, dia=JUNIO_10, importe="500.00", direccion="incoming")
    session.commit()
    datos = enlace(
        entrada=pata("cash", entrada.id, "500.00"),
        salida=pata("bank", salida.id, "500.00"),
        tipo="own_transfer",
        alias=None,
    )

    link = _servicio(session, settings).create_link(datos)

    assert link["profit_eur"] == Decimal("0.00")
    assert link["counterparty_alias"] is None
    assert session.scalars(select(Counterparty)).all() == []
    creaciones = _auditoria(session, "create")
    assert [a.entity_id for a in creaciones] == [str(link["id"])]


def test_importe_parcial_no_supera_pendiente(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="300.00", direccion="incoming")
    salidas = [
        efectivo(session, dia=JUNIO_10, importe=importe, direccion="outgoing")
        for importe in ("100.00", "200.00", "1.00")
    ]
    session.commit()
    servicio = _servicio(session, settings)

    servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "100.00"),
            salida=pata("cash", salidas[0].id, "100.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    assert servicio.remaining_amount("bank", entrada.id) == Decimal("200.00")
    servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "200.00"),
            salida=pata("cash", salidas[1].id, "200.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=pata("bank", entrada.id, "1.00"),
                salida=pata("cash", salidas[2].id, "1.00"),
                tipo="own_transfer",
                alias=None,
            )
        )

    assert _codigo(exc) == "IMPORTE_SUPERIOR_PENDIENTE"
    assert servicio.remaining_amount("bank", entrada.id) == Decimal("0.00")
    candidatos = [c["source_id"] for c in servicio.list_candidates("incoming")]
    assert entrada.id not in candidatos


def test_baja_exige_confirmacion_y_libera_patas(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    servicio = _servicio(session, settings)
    datos = _p2p_usdc(session)
    link = servicio.create_link(datos)
    entrada_id = datos.incoming.source_id
    salida_id = datos.outgoing.source_id

    with pytest.raises(DomainError) as exc:
        servicio.deactivate_link(link["id"])
    assert _codigo(exc) == "CONFIRMACION_REQUERIDA"
    assert servicio.get_link(link["id"])["is_active"] is True

    baja = servicio.deactivate_link(link["id"], confirm=True, reason="Error de carga")
    assert baja["is_active"] is False and baja["deactivated_at"] is not None
    assert session.scalars(select(TransferLink)).all() != []
    assert len(session.scalars(select(TransferLinkLeg)).all()) == 2
    assert len(_auditoria(session, "deactivate")) == 1
    candidatos = {
        (c["source_kind"], c["source_id"])
        for side in ("incoming", "outgoing")
        for c in servicio.list_candidates(side)
    }
    assert ("bank", entrada_id) in candidatos
    assert ("chain", salida_id) in candidatos

    nuevo = servicio.create_link(datos)
    assert nuevo["status"] == "ok"
    assert nuevo["id"] != link["id"]


def test_correccion_invalida_no_cambia_nada_y_valida_audita(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({})
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="100.00", direccion="outgoing")
    otro = banco(session, dia=JUNIO_10, importe="80.00", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)
    link = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "100.00"),
            salida=pata("cash", salida.id, "100.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    antes = servicio.get_link(link["id"])
    auditorias_antes = len(session.scalars(select(AuditLog)).all())

    with pytest.raises(DomainError) as exc:
        servicio.update_link(
            link["id"],
            enlace(
                entrada=pata("bank", entrada.id, "80.00"),
                salida=pata("bank", otro.id, "80.00"),  # movimiento distinto, sentido incorrecto
                tipo="own_transfer",
                alias=None,
            ),
        )
    assert _codigo(exc) == "PATA_NO_VALIDA"
    assert servicio.get_link(link["id"]) == antes
    assert len(session.scalars(select(AuditLog)).all()) == auditorias_antes

    corregido = servicio.update_link(
        link["id"],
        enlace(
            entrada=pata("bank", entrada.id, "80.00"),
            salida=pata("cash", salida.id, "80.00"),
            tipo="own_transfer",
            alias=None,
            comision="0.025",
            modo="pct_outgoing",
        ),
        reason="Importe corregido",
    )

    assert corregido["fee_eur"] == Decimal("2.00")
    assert corregido["profit_eur"] == Decimal("-2.00")
    auditoria = _auditoria(session, "update")
    assert len(auditoria) == 1
    assert auditoria[0].before_json is not None and auditoria[0].after_json is not None
    assert auditoria[0].before_json["fee_eur"] == "0.00"
    assert auditoria[0].after_json["fee_eur"] == "2.00"


def test_p2p_rechaza_alias_con_nif(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    datos = enlace(
        entrada=pata("bank", entrada.id, "10.00"),
        salida=pata("cash", salida.id, "10.00"),
        alias="12345678Z",
    )

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(datos)

    assert "12345678Z" not in exc.value.message
    assert session.scalars(select(Counterparty)).all() == []
    assert session.scalars(select(TransferLink)).all() == []


def test_comision_pct_sobre_salida_descuenta_beneficio(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    datos = _p2p_usdc(session, comision="0.025", modo="pct_outgoing")

    link = _servicio(session, settings).create_link(datos)

    assert link["fee_eur"] == Decimal("2.31")
    assert link["profit_eur"] == Decimal("5.10")


def test_fecha_por_defecto_es_la_pata_mas_tardia(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_12, importe="100.00", direccion="outgoing")
    entrada_2 = banco(session, dia=JUNIO_10, importe="50.00", direccion="incoming")
    salida_2 = efectivo(session, dia=JUNIO_12, importe="50.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)

    por_defecto = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "100.00"),
            salida=pata("cash", salida.id, "100.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    explicita = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada_2.id, "50.00"),
            salida=pata("cash", salida_2.id, "50.00"),
            tipo="own_transfer",
            alias=None,
            fecha=JUNIO_11,
        )
    )

    assert por_defecto["link_date"] == JUNIO_12
    assert explicita["link_date"] == JUNIO_11


# ----- casos de borde -------------------------------------------------------------------------


def test_movimiento_inexistente_no_crea_enlace(session: Session, settings: Settings) -> None:
    salida = efectivo(session, dia=JUNIO_10, importe="5.00", direccion="outgoing")
    session.commit()
    datos = enlace(
        entrada=pata("bank", 999_999, "5.00"),
        salida=pata("cash", salida.id, "5.00"),
        tipo="own_transfer",
        alias=None,
    )

    with pytest.raises(NotFoundError):
        _servicio(session, settings).create_link(datos)
    assert session.scalars(select(TransferLink)).all() == []


def test_pata_en_sentido_contrario_se_rechaza(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="5.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="5.00", direccion="outgoing")
    session.commit()
    datos = enlace(
        entrada=pata("cash", salida.id, "5.00"),  # salida puesta como entrada
        salida=pata("bank", entrada.id, "5.00"),
        tipo="own_transfer",
        alias=None,
    )

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(datos)
    assert _codigo(exc) == "PATA_NO_VALIDA"


def test_importe_no_positivo_o_float_se_rechaza_en_el_esquema() -> None:
    with pytest.raises(ValidationError):
        LinkLegInput(source_kind="bank", source_id=1, amount=Decimal("0"))
    with pytest.raises(ValidationError):
        LinkLegInput(source_kind="bank", source_id=1, amount=Decimal("-1"))
    with pytest.raises(ValidationError):
        LinkLegInput(source_kind="bank", source_id=1, amount=1.5)  # type: ignore[arg-type]


def test_mismo_movimiento_en_las_dos_patas_es_duplicado(
    session: Session, settings: Settings
) -> None:
    """CB-04: una pata entrante y otra saliente sobre el mismo movimiento dan PATA_DUPLICADA."""
    movimiento = banco(session, dia=JUNIO_10, importe="5.00", direccion="incoming")
    session.commit()
    datos = enlace(
        entrada=pata("bank", movimiento.id, "5.00"),
        salida=pata("bank", movimiento.id, "5.00"),
        tipo="own_transfer",
        alias=None,
    )

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(datos)
    assert _codigo(exc) == "PATA_DUPLICADA"


@pytest.mark.parametrize(
    "estado_banco, duplicado",
    [("pending", False), ("completed", True)],
)
def test_banco_pendiente_o_duplicado_no_es_candidato(
    session: Session,
    settings: Settings,
    estado_banco: str,
    duplicado: bool,
) -> None:
    no_valido = banco(
        session,
        dia=JUNIO_10,
        importe="20.00",
        direccion="incoming",
        estado=estado_banco,
        duplicado=duplicado,
    )
    salida = efectivo(session, dia=JUNIO_10, importe="20.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)

    assert all(c["source_id"] != no_valido.id for c in servicio.list_candidates("incoming"))
    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=pata("bank", no_valido.id, "20.00"),
                salida=pata("cash", salida.id, "20.00"),
                tipo="own_transfer",
                alias=None,
            )
        )
    assert _codigo(exc) == "MOVIMIENTO_NO_VALIDO"


@pytest.mark.parametrize(
    "estado, revertida",
    [("pending", None), ("confirmed", "2026-06-10T13:00:00+00:00")],
)
def test_cripto_no_confirmada_o_revertida_no_es_candidata(
    session: Session, settings: Settings, estado: str, revertida: str | None
) -> None:
    from datetime import datetime

    cartera_activa = cartera(session)
    fuera = cadena(
        session,
        cartera_activa,
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="30",
        direccion="incoming",
        estado=estado,
        revertida=None if revertida is None else datetime.fromisoformat(revertida),
    )
    session.commit()
    servicio = _servicio(session, settings)

    assert all(c["source_id"] != fuera.id for c in servicio.list_candidates("incoming"))


def test_cartera_dada_de_baja_no_da_candidatos_y_su_enlace_avisa(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    inactiva = cartera(session, activa=False)
    cadena_inactiva = cadena(
        session, inactiva, code="USDC_BASE", dia=JUNIO_10, importe="10", direccion="outgoing"
    )
    session.commit()
    servicio = _servicio(session, settings)
    assert all(c["source_id"] != cadena_inactiva.id for c in servicio.list_candidates("outgoing"))

    activa = cartera(session)
    tx = cadena(session, activa, code="USDC_BASE", dia=JUNIO_10, importe="10", direccion="outgoing")
    entrada = banco(session, dia=JUNIO_10, importe="10.80", direccion="incoming")
    session.commit()
    link = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "10.80"),
            salida=pata("chain", tx.id, "10"),
        )
    )
    # Pasar la cartera a inactiva después de enlazar: el enlace sigue listado con aviso.
    activa.is_active = False
    session.commit()

    listado = servicio.list_links()
    assert [row["id"] for row in listado] == [link["id"]]
    assert listado[0]["wallet_inactive"] is True


def test_fuente_caida_con_precio_manual_queda_pendiente_sin_error(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-10: cripto sin EUR/USD para la fecha, con precio manual, queda pendiente."""
    instalar_tipos({})
    tx = cadena(
        session,
        cartera(session),
        code="TKN_BASE",
        dia=JUNIO_10,
        importe="50",
        direccion="outgoing",
        simbolo="TKN",
    )
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=pata("bank", entrada.id, "100.00"),
            salida=pata("chain", tx.id, "50", precio="2.00"),
        )
    )

    assert link["status"] == "pendiente"
    assert link["profit_eur"] is None
    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert salida["valuation_status"] == "pending"
    assert salida["eur_value"] is None
    assert salida["usd_price"] == Decimal("2.00")
    assert salida["fx_rate_eur_usd"] is None


def test_comision_porcentual_con_salida_pendiente_deja_comision_sin_valor(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-18: con la salida pendiente, la comisión porcentual queda sin valor y el beneficio también."""
    instalar_tipos({})
    tx = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="10",
        direccion="outgoing",
    )
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=pata("bank", entrada.id, "10.00"),
            salida=pata("chain", tx.id, "10"),
            comision="0.025",
            modo="pct_outgoing",
        )
    )

    assert link["fee_eur"] is None
    assert link["profit_eur"] is None
    assert link["status"] == "pendiente"


def test_comision_fuera_de_rango_se_rechaza(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=pata("bank", entrada.id, "10.00"),
                salida=pata("cash", salida.id, "10.00"),
                tipo="own_transfer",
                alias=None,
                comision="1",
                modo="pct_outgoing",
            )
        )
    assert _codigo(exc) == "COMISION_NO_VALIDA"
    with pytest.raises(ValidationError):
        enlace(
            entrada=pata("bank", entrada.id, "10.00"),
            salida=pata("cash", salida.id, "10.00"),
            tipo="own_transfer",
            alias=None,
            comision="-1",
        )


def test_fecha_no_valida_se_rechaza(session: Session) -> None:
    with pytest.raises(ValidationError):
        TransferLinkCreate(
            link_kind="own_transfer",
            link_date="2026-13-01",  # type: ignore[arg-type]
            incoming=LinkLegInput(source_kind="bank", source_id=1, amount=Decimal("1")),
            outgoing=LinkLegInput(source_kind="cash", source_id=1, amount=Decimal("1")),
        )


def test_correccion_que_supera_el_pendiente_se_rechaza(
    session: Session, settings: Settings
) -> None:
    """CB-13: corregir un enlace no puede superar lo que queda libre del movimiento."""
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida_a = efectivo(session, dia=JUNIO_10, importe="40.00", direccion="outgoing")
    salida_b = efectivo(session, dia=JUNIO_10, importe="60.00", direccion="outgoing")
    salida_c = efectivo(session, dia=JUNIO_10, importe="50.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    link_a = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "40.00"),
            salida=pata("cash", salida_a.id, "40.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    servicio.create_link(
        enlace(
            entrada=pata("bank", entrada.id, "60.00"),
            salida=pata("cash", salida_b.id, "60.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    antes = servicio.get_link(link_a["id"])

    with pytest.raises(DomainError) as exc:
        servicio.update_link(
            link_a["id"],
            enlace(
                entrada=pata("bank", entrada.id, "50.00"),
                salida=pata("cash", salida_c.id, "50.00"),
                tipo="own_transfer",
                alias=None,
            ),
        )
    assert _codigo(exc) == "IMPORTE_SUPERIOR_PENDIENTE"
    assert servicio.get_link(link_a["id"]) == antes


def test_movimiento_puede_repartirse_en_varios_enlaces_hasta_su_importe(
    session: Session, settings: Settings
) -> None:
    """CB-15: 40 + 60 agotan un movimiento de 100; un importe más lo rechaza."""
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salidas = [
        efectivo(session, dia=JUNIO_10, importe=importe, direccion="outgoing")
        for importe in ("40.00", "60.00", "1.00")
    ]
    session.commit()
    servicio = _servicio(session, settings)
    for importe, salida in (("40.00", salidas[0]), ("60.00", salidas[1])):
        servicio.create_link(
            enlace(
                entrada=pata("bank", entrada.id, importe),
                salida=pata("cash", salida.id, importe),
                tipo="own_transfer",
                alias=None,
            )
        )

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=pata("bank", entrada.id, "1.00"),
                salida=pata("cash", salidas[2].id, "1.00"),
                tipo="own_transfer",
                alias=None,
            )
        )
    assert _codigo(exc) == "IMPORTE_SUPERIOR_PENDIENTE"


def test_beneficio_es_la_resta_de_centimos_ya_redondeados(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-16: el beneficio sale de los céntimos guardados de cada pata y de la comisión."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    datos = _p2p_usdc(session, comision="0.025", modo="pct_outgoing")
    link = _servicio(session, settings).create_link(datos)

    entrada = next(leg for leg in link["legs"] if leg["side"] == "incoming")
    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert entrada["eur_value"] - salida["eur_value"] - link["fee_eur"] == link["profit_eur"]
    assert link["profit_eur"] == Decimal("5.10")


def test_resolve_fee_redondea_medio_hacia_arriba_y_valida_rango() -> None:
    assert resolve_fee("fixed_eur", Decimal("0"), None) == Decimal("0.00")
    assert resolve_fee("fixed_eur", Decimal("1.234"), None) == Decimal("1.23")
    # 1,00 × 0,125 = 0,125: ROUND_HALF_UP lo lleva a 0,13 (no 0,12 del redondeo bancario).
    assert resolve_fee("pct_outgoing", Decimal("0.125"), Decimal("1.00")) == Decimal("0.13")
    assert resolve_fee("pct_outgoing", Decimal("0.025"), None) is None
    with pytest.raises(DomainError) as exc:
        resolve_fee("pct_outgoing", Decimal("1"), Decimal("10"))
    assert _codigo(exc) == "COMISION_NO_VALIDA"
    with pytest.raises(DomainError):
        resolve_fee("fixed_eur", Decimal("-0.01"), None)


def test_listado_filtra_por_tipo_fecha_pendientes_e_inactivos(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({})
    entrada_a = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida_a = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    tx = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_12,
        importe="10",
        direccion="outgoing",
    )
    entrada_b = banco(session, dia=JUNIO_12, importe="10.00", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)
    ok = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada_a.id, "10.00"),
            salida=pata("cash", salida_a.id, "10.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    pendiente = servicio.create_link(
        enlace(entrada=pata("bank", entrada_b.id, "10.00"), salida=pata("chain", tx.id, "10"))
    )
    entrada_c = banco(session, dia=JUNIO_11, importe="0.01", direccion="incoming")
    salida_c = efectivo(session, dia=JUNIO_11, importe="0.01", direccion="outgoing")
    session.commit()
    dada_de_baja = servicio.create_link(
        enlace(
            entrada=pata("bank", entrada_c.id, "0.01"),
            salida=pata("cash", salida_c.id, "0.01"),
            tipo="own_transfer",
            alias=None,
            fecha=JUNIO_11,
        )
    )
    servicio.deactivate_link(dada_de_baja["id"], confirm=True)

    activos = {row["id"] for row in servicio.list_links()}
    assert activos == {ok["id"], pendiente["id"]}
    assert {
        row["id"] for row in servicio.list_links(TransferLinkFilter(include_inactive=True))
    } == {
        ok["id"],
        pendiente["id"],
        dada_de_baja["id"],
    }
    solo_pendientes = servicio.list_links(TransferLinkFilter(only_pending=True))
    assert [row["id"] for row in solo_pendientes] == [pendiente["id"]]
    por_fecha = servicio.list_links(TransferLinkFilter(date_from=JUNIO_12))
    assert [row["id"] for row in por_fecha] == [pendiente["id"]]
    assert [row["id"] for row in servicio.list_links(TransferLinkFilter(link_kind="p2p"))] == [
        pendiente["id"]
    ]


def test_enlace_inexistente_no_se_consulta(session: Session, settings: Settings) -> None:
    with pytest.raises(NotFoundError):
        _servicio(session, settings).get_link(424242)
