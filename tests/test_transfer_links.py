"""Enlaces de transferencia: alta, corrección, baja, candidatos, nota y listado.

Cubre RF-32 a RF-40 y RNF-06 del servicio ``TransferLinkService``: una entrada completa y una
salida completa, sin tipo ni contraparte ni comisión, con nota local. Los tipos EUR/USD se fijan
con ``instalar_tipos``; ninguna prueba sale a la red (``sin_red`` lo impide).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    banco,
    bloquear_red,
    cachear_tipo,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    movimiento_enlace,
)
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    Counterparty,
    ExchangeRate,
    TransferLink,
    TransferLinkLeg,
)
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    LinkLegInput,
    TransferLinkCreate,
    TransferLinkFilter,
)
from crypto_manager.operations.transfer_links import TransferLinkService

JUNIO_9 = date(2026, 6, 9)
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


def _eur_usdc(session: Session) -> Any:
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
        entrada=movimiento_enlace("bank", entrada.id), salida=movimiento_enlace("chain", salida.id)
    )


# ----- escenarios de la spec -----------------------------------------------------------------


def test_enlace_eur_y_usdc_calcula_beneficio_sin_comision(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    datos = _eur_usdc(session)

    link = _servicio(session, settings).create_link(datos)

    assert link["status"] == "ok"
    assert link["eur_in"] == Decimal("100.00")
    assert link["eur_out"] == Decimal("92.59")
    assert link["profit_eur"] == Decimal("7.41")
    assert link["link_date"] == JUNIO_10
    assert link["notes"] == ""
    assert {"link_kind", "counterparty_alias", "fee_eur"}.isdisjoint(link)
    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert salida["amount"] == Decimal("100")
    assert salida["fx_rate_eur_usd"] == Decimal("1.08")
    assert salida["fx_rate_date"] == JUNIO_10
    assert salida["fx_source"] == "frankfurter"
    assert salida["fx_source"] == "frankfurter"
    assert session.scalars(select(Counterparty)).all() == []


def test_transferencia_propia_sin_alias_y_beneficio_cero(
    session: Session, settings: Settings
) -> None:
    salida = banco(session, dia=JUNIO_10, importe="500.00", direccion="outgoing")
    entrada = efectivo(session, dia=JUNIO_10, importe="500.00", direccion="incoming")
    session.commit()
    datos = enlace(
        entrada=movimiento_enlace("cash", entrada.id), salida=movimiento_enlace("bank", salida.id)
    )

    link = _servicio(session, settings).create_link(datos)

    assert link["profit_eur"] == Decimal("0.00")
    assert session.scalars(select(Counterparty)).all() == []
    creaciones = _auditoria(session, "create")
    assert [a.entity_id for a in creaciones] == [str(link["id"])]


def test_movimiento_enlazado_es_completo_sin_importe_propio(
    session: Session, settings: Settings
) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="300.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="300.00", direccion="outgoing")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
        )
    )

    assert {leg["amount"] for leg in link["legs"]} == {Decimal("300.00")}
    with pytest.raises(ValidationError):
        LinkLegInput(source_kind="bank", source_id=1, amount=Decimal("100"))  # type: ignore[call-arg]


def test_movimiento_solo_pertenece_a_un_enlace_activo(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="300.00", direccion="incoming")
    salida_a = efectivo(session, dia=JUNIO_10, importe="300.00", direccion="outgoing")
    salida_b = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida_a.id),
        )
    )

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("cash", salida_b.id),
            )
        )

    assert _codigo(exc) == "MOVIMIENTO_YA_ENLAZADO"
    candidatos = [c["source_id"] for c in servicio.list_candidates("incoming")]
    assert entrada.id not in candidatos
    assert all(c["amount"] > 0 for c in servicio.list_candidates("outgoing"))


def test_candidatos_traen_el_importe_completo(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="300.00", direccion="incoming")
    session.commit()

    candidatos = _servicio(session, settings).list_candidates("incoming")

    assert [(c["source_id"], c["amount"]) for c in candidatos] == [(entrada.id, Decimal("300.00"))]


def test_baja_exige_confirmacion_y_libera_movimientos(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    cachear_tipo(session, JUNIO_10, "1.08")
    servicio = _servicio(session, settings)
    datos = _eur_usdc(session)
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
    session: Session, settings: Settings
) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="100.00", direccion="outgoing")
    otro = banco(session, dia=JUNIO_10, importe="80.00", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
        )
    )
    antes = servicio.get_link(link["id"])
    auditorias_antes = len(session.scalars(select(AuditLog)).all())

    with pytest.raises(DomainError) as exc:
        servicio.update_link(
            link["id"],
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("bank", otro.id),
            ),
        )
    assert _codigo(exc) == "MOVIMIENTO_NO_VALIDO"
    assert servicio.get_link(link["id"]) == antes
    assert len(session.scalars(select(AuditLog)).all()) == auditorias_antes

    corregido = servicio.update_link(
        link["id"],
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="Pago de alquiler",
        ),
        reason="Nota añadida",
    )

    assert corregido["notes"] == "Pago de alquiler"
    auditoria = _auditoria(session, "update")
    assert len(auditoria) == 1
    assert auditoria[0].before_json is not None and auditoria[0].after_json is not None
    assert auditoria[0].before_json["notes_changed"] is False
    assert auditoria[0].after_json["notes_changed"] is True
    assert "Pago de alquiler" not in json.dumps(auditoria[0].after_json)


def test_nota_se_guarda_y_vaciarla_la_borra(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="Cena",
        )
    )
    assert link["notes"] == "Cena"

    vacio = servicio.update_link(
        link["id"],
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
        ),
    )

    assert vacio["notes"] == ""
    assert _auditoria(session, "update")[0].after_json["notes_changed"] is True


@pytest.mark.parametrize(
    "texto",
    [
        "Pago a 12345678Z",
        "DNI Y1234567L",
        "IBAN ES91 2100 0418 4502 0005 1332",
        "cuenta ES9121000418450200051332",
    ],
)
def test_nota_no_admite_nif_dni_nie_ni_iban(
    session: Session, settings: Settings, texto: str
) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("cash", salida.id),
                notas=texto,
            )
        )

    assert _codigo(exc) == "NOTA_NO_VALIDA"
    assert texto not in exc.value.message
    assert session.scalars(select(TransferLink)).all() == []


def test_nota_de_mas_de_500_caracteres_se_rechaza(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("cash", salida.id),
                notas="x" * 501,
            )
        )

    assert _codigo(exc) == "NOTA_NO_VALIDA"
    assert session.scalars(select(TransferLink)).all() == []


def test_nota_de_500_caracteres_se_acepta(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="x" * 500,
        )
    )

    assert len(link["notes"]) == 500


def test_fecha_del_enlace_es_el_movimiento_mas_tardio(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_12, importe="100.00", direccion="outgoing")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
        )
    )

    assert link["link_date"] == JUNIO_12


# ----- casos de borde -------------------------------------------------------------------------


def test_movimiento_inexistente_no_crea_enlace(session: Session, settings: Settings) -> None:
    salida = efectivo(session, dia=JUNIO_10, importe="5.00", direccion="outgoing")
    session.commit()
    datos = enlace(
        entrada=movimiento_enlace("bank", 999_999), salida=movimiento_enlace("cash", salida.id)
    )

    with pytest.raises(NotFoundError):
        _servicio(session, settings).create_link(datos)
    assert session.scalars(select(TransferLink)).all() == []


def test_movimiento_en_sentido_contrario_se_rechaza(session: Session, settings: Settings) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="5.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="5.00", direccion="outgoing")
    session.commit()
    datos = enlace(
        entrada=movimiento_enlace("cash", salida.id), salida=movimiento_enlace("bank", entrada.id)
    )

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(datos)
    assert _codigo(exc) == "MOVIMIENTO_NO_VALIDO"


def test_mismo_movimiento_en_entrada_y_salida_es_duplicado(
    session: Session, settings: Settings
) -> None:
    movimiento = banco(session, dia=JUNIO_10, importe="5.00", direccion="incoming")
    session.commit()
    datos = enlace(
        entrada=movimiento_enlace("bank", movimiento.id),
        salida=movimiento_enlace("bank", movimiento.id),
    )

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(datos)
    assert _codigo(exc) == "MOVIMIENTO_DUPLICADO"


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
                entrada=movimiento_enlace("bank", no_valido.id),
                salida=movimiento_enlace("cash", salida.id),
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

    assert all(
        c["source_id"] != fuera.id for c in _servicio(session, settings).list_candidates("incoming")
    )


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
            entrada=movimiento_enlace("bank", entrada.id), salida=movimiento_enlace("chain", tx.id)
        )
    )
    # Pasar la cartera a inactiva después de enlazar: el enlace sigue listado con aviso.
    activa.is_active = False
    session.commit()

    listado = servicio.list_links()
    assert [row["id"] for row in listado] == [link["id"]]
    assert listado[0]["wallet_inactive"] is True


def test_cripto_que_no_es_stablecoin_se_rechaza_sin_escribir(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-46: una cripto que no es stablecoin USD se rechaza con ACTIVO_SIN_VALOR_EUR."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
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

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", tx.id),
            )
        )

    assert _codigo(exc) == "ACTIVO_SIN_VALOR_EUR"
    assert "movimiento on-chain" in exc.value.message
    assert session.scalars(select(TransferLink)).all() == []
    assert session.scalars(select(TransferLinkLeg)).all() == []


def test_stablecoin_sin_tipo_de_la_fecha_rechaza_el_alta(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-46: sin tipo para la fecha el alta se rechaza con SIN_TIPO_EUR y no escribe nada."""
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

    with pytest.raises(DomainError) as exc:
        _servicio(session, settings).create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", tx.id),
            )
        )

    assert _codigo(exc) == "SIN_TIPO_EUR"
    assert "cuaderno de carteras" in exc.value.message
    assert session.scalars(select(TransferLink)).all() == []


def test_correccion_que_toma_movimiento_ya_enlazado_se_rechaza(
    session: Session, settings: Settings
) -> None:
    """RF-33: corregir un enlace no puede tomar un movimiento de otro enlace activo."""
    entrada_a = banco(session, dia=JUNIO_10, importe="40.00", direccion="incoming")
    entrada_b = banco(session, dia=JUNIO_10, importe="60.00", direccion="incoming")
    salida_a = efectivo(session, dia=JUNIO_10, importe="40.00", direccion="outgoing")
    salida_b = efectivo(session, dia=JUNIO_10, importe="60.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    link_a = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_a.id),
            salida=movimiento_enlace("cash", salida_a.id),
        )
    )
    servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_b.id),
            salida=movimiento_enlace("cash", salida_b.id),
        )
    )
    antes = servicio.get_link(link_a["id"])

    with pytest.raises(DomainError) as exc:
        servicio.update_link(
            link_a["id"],
            enlace(
                entrada=movimiento_enlace("bank", entrada_a.id),
                salida=movimiento_enlace("cash", salida_b.id),
            ),
        )
    assert _codigo(exc) == "MOVIMIENTO_YA_ENLAZADO"
    assert servicio.get_link(link_a["id"]) == antes


def test_movimiento_no_se_reparte_en_varios_enlaces(session: Session, settings: Settings) -> None:
    """RF-33: sin importes parciales, un movimiento de entrada solo sirve a un enlace activo."""
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salidas = [
        efectivo(session, dia=JUNIO_10, importe="40.00", direccion="outgoing") for _ in range(2)
    ]
    session.commit()
    servicio = _servicio(session, settings)
    servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salidas[0].id),
        )
    )

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("cash", salidas[1].id),
            )
        )
    assert _codigo(exc) == "MOVIMIENTO_YA_ENLAZADO"


def test_listado_filtra_fecha_y_bajas_sin_estado_pendiente(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-45: todo enlace se lista valorado; el filtro de pendientes ya no existe."""
    instalar_tipos({JUNIO_12: ("1.08", JUNIO_12)})
    cachear_tipo(session, JUNIO_12, "1.08")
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
    entrada_c = banco(session, dia=JUNIO_11, importe="0.01", direccion="incoming")
    salida_c = efectivo(session, dia=JUNIO_11, importe="0.01", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    ok = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_a.id),
            salida=movimiento_enlace("cash", salida_a.id),
        )
    )
    usdc = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_b.id),
            salida=movimiento_enlace("chain", tx.id),
        )
    )
    dada_de_baja = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_c.id),
            salida=movimiento_enlace("cash", salida_c.id),
        )
    )
    servicio.deactivate_link(dada_de_baja["id"], confirm=True)

    activos = {row["id"] for row in servicio.list_links()}
    assert activos == {ok["id"], usdc["id"]}
    assert {
        row["id"] for row in servicio.list_links(TransferLinkFilter(include_inactive=True))
    } == {ok["id"], usdc["id"], dada_de_baja["id"]}
    assert {
        row["status"] for row in servicio.list_links(TransferLinkFilter(include_inactive=True))
    } == {"ok"}
    por_fecha = servicio.list_links(TransferLinkFilter(date_from=JUNIO_12))
    assert [row["id"] for row in por_fecha] == [usdc["id"]]
    assert por_fecha[0]["profit_eur"] == Decimal("0.74")
    assert "only_pending" not in TransferLinkFilter.model_fields
    with pytest.raises(DomainError, match="invertido"):
        servicio.list_links(TransferLinkFilter(date_from=JUNIO_12, date_to=JUNIO_10))


def test_candidatos_solo_eur_y_stablecoins_sin_mirar_el_tipo(
    session: Session, settings: Settings
) -> None:
    """RF-50 (decisión del titular): los candidatos son EUR y stablecoins USD configuradas, con
    o sin tipo en caché; el tipo se comprueba al guardar. Una cripto que no es stablecoin no es
    candidata."""
    cartera_a = cartera(session)
    cadena(
        session,
        cartera_a,
        code="TKN_BASE",
        dia=JUNIO_10,
        importe="5",
        direccion="outgoing",
        simbolo="TKN",
    )
    sin_tipo = cadena(
        session, cartera_a, code="USDC_BASE", dia=JUNIO_11, importe="7", direccion="outgoing"
    )
    con_tipo = cadena(
        session, cartera_a, code="USDC_BASE", dia=JUNIO_12, importe="9", direccion="outgoing"
    )
    cachear_tipo(session, JUNIO_12, "1.08")
    session.commit()
    servicio = _servicio(session, settings)

    ids = {(c["source_kind"], c["source_id"]) for c in servicio.list_candidates("outgoing")}
    assert ids == {("chain", sin_tipo.id), ("chain", con_tipo.id)}

    cachear_tipo(session, JUNIO_11, "1.09")
    ids = {(c["source_kind"], c["source_id"]) for c in servicio.list_candidates("outgoing")}
    assert ids == {("chain", sin_tipo.id), ("chain", con_tipo.id)}


def test_correccion_sin_tipo_no_cambia_el_enlace_guardado(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-45 y RF-46: si la corrección no se puede valorar, el enlace guardado queda igual."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    cachear_tipo(session, JUNIO_10, "1.08")
    datos = _eur_usdc(session)
    servicio = _servicio(session, settings)
    link = servicio.create_link(datos)
    antes = servicio.get_link(link["id"])
    sin_tipo = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_12,
        importe="20",
        direccion="outgoing",
    )
    session.commit()

    with pytest.raises(DomainError) as exc:
        servicio.update_link(
            link["id"],
            enlace(
                entrada=movimiento_enlace("bank", datos.incoming.source_id),
                salida=movimiento_enlace("chain", sin_tipo.id),
            ),
        )

    assert _codigo(exc) == "SIN_TIPO_EUR"
    assert servicio.get_link(link["id"]) == antes


def test_enlace_inexistente_no_se_consulta(session: Session, settings: Settings) -> None:
    with pytest.raises(NotFoundError):
        _servicio(session, settings).get_link(424242)


def test_auditoria_de_alta_no_incluye_el_texto_de_la_nota(
    session: Session, settings: Settings
) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    _servicio(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="Nota privada",
        )
    )

    creado = _auditoria(session, "create")[0]
    assert "Nota privada" not in json.dumps(creado.after_json)
    assert creado.after_json["notes_changed"] is True


def test_auditoria_de_correccion_y_baja_no_incluye_el_texto_de_la_nota(
    session: Session, settings: Settings
) -> None:
    entrada = banco(session, dia=JUNIO_10, importe="10.00", direccion="incoming")
    salida = efectivo(session, dia=JUNIO_10, importe="10.00", direccion="outgoing")
    session.commit()
    servicio = _servicio(session, settings)
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="Primera",
        )
    )
    servicio.update_link(
        link["id"],
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("cash", salida.id),
            notas="Segunda",
        ),
    )
    servicio.deactivate_link(link["id"], confirm=True)

    registros = [
        *_auditoria(session, "update"),
        *_auditoria(session, "deactivate"),
    ]
    assert len(registros) == 2
    volcado = json.dumps([[r.before_json, r.after_json] for r in registros])
    assert "Primera" not in volcado
    assert "Segunda" not in volcado
    assert _auditoria(session, "update")[0].after_json["notes_changed"] is True


def test_comando_de_creacion_usa_schema_sin_tipo_ni_comision() -> None:
    with pytest.raises(ValidationError):
        TransferLinkCreate(
            incoming=LinkLegInput(source_kind="bank", source_id=1),
            outgoing=LinkLegInput(source_kind="cash", source_id=1),
            link_kind="own_transfer",  # type: ignore[call-arg]
        )


JUNIO_13 = date(2026, 6, 13)  # sábado: su tipo efectivo es el del viernes 12


def test_sabado_es_candidato_con_el_tipo_del_viernes_en_cache(
    session: Session, settings: Settings
) -> None:
    """Un sábado con el tipo del viernes en caché es candidato (la lista no mira el tipo)."""
    tx = cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_13, importe="9", direccion="outgoing"
    )
    cachear_tipo(session, JUNIO_12, "1.08")
    session.commit()

    ids = {
        (c["source_kind"], c["source_id"])
        for c in _servicio(session, settings).list_candidates("outgoing")
    }

    assert ids == {("chain", tx.id)}


def test_sabado_sin_tipo_previo_es_candidato_y_el_alta_lo_valora_contra_la_fuente(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Sin tipo en caché el sábado sigue siendo candidato: la lista no lee el tipo y el alta
    consulta la fuente, que da el viernes."""
    tx = cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_13, importe="9", direccion="outgoing"
    )
    entrada = banco(session, dia=JUNIO_13, importe="8.33", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)
    assert [c["source_id"] for c in servicio.list_candidates("outgoing")] == [tx.id]

    instalar_tipos({JUNIO_13: ("1.08", JUNIO_12)})
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id), salida=movimiento_enlace("chain", tx.id)
        )
    )

    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert salida["fx_rate_date"] == JUNIO_12
    assert salida["eur_value"] == Decimal("8.33")


def test_alta_sin_red_y_sin_manual_rechaza_stablecoin_candidata(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Candidata sin tipo: sin red ni manual, el alta se rechaza con SIN_TIPO_EUR y no escribe."""
    instalar_tipos({})  # la fuente no responde
    tx = cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_13, importe="9", direccion="outgoing"
    )
    entrada = banco(session, dia=JUNIO_13, importe="8.33", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)
    assert [c["source_id"] for c in servicio.list_candidates("outgoing")] == [tx.id]

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", tx.id),
            )
        )

    assert _codigo(exc) == "SIN_TIPO_EUR"
    assert session.scalars(select(TransferLink)).all() == []


def test_alta_de_sabado_guarda_la_fecha_efectiva_del_viernes(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """La valoración consulta la fuente para el sábado; la fuente devuelve el viernes y el
    enlace guarda esa fecha efectiva."""
    instalar_tipos({JUNIO_13: ("1.08", JUNIO_12)})
    tx = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_13,
        importe="108",
        direccion="outgoing",
    )
    entrada = banco(session, dia=JUNIO_13, importe="100.00", direccion="incoming")
    session.commit()

    link = _servicio(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id), salida=movimiento_enlace("chain", tx.id)
        )
    )

    salida = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert salida["fx_rate_date"] == JUNIO_12
    assert salida["eur_value"] == Decimal("100.00")
    assert link["profit_eur"] == Decimal("0.00")


# ----- RF-53 a RF-55 y CB-01 a CB-05: detalle y resolución de candidatos ----------------------


def test_detalle_de_candidatos_ordena_por_fecha_descendente_y_limita_a_diez(
    session: Session, settings: Settings
) -> None:
    """RF-54: los recomendados son los 10 no enlazados más recientes del lado, más recientes primero."""
    movimientos = [
        banco(
            session,
            dia=JUNIO_10 + timedelta(days=n),
            importe=f"{10 + n}.00",
            direccion="incoming",
        )
        for n in range(12)
    ]
    session.commit()
    servicio = _servicio(session, settings)

    filas = servicio.list_candidate_details("incoming")

    assert [fila["id"] for fila in filas] == [f"banco:{tx.id}" for tx in reversed(movimientos[2:])]
    assert [fila["cuenta"] for fila in filas] == ["Banco"] * 10
    assert [fila["origen"] for fila in filas] == ["banco"] * 10
    assert [fila["valor_eur"] for fila in filas] == [
        Decimal(f"{10 + n}.00") for n in reversed(range(2, 12))
    ]
    assert all(
        {"id", "cuenta", "origen", "valor_eur", "source_kind", "source_id", "local_date"}
        <= set(fila)
        for fila in filas
    )


def test_detalle_de_candidatos_incluye_cuenta_origen_y_valor_local(
    session: Session, settings: Settings
) -> None:
    """RF-54: banco, efectivo, alias de wallet y dirección abreviada; valor local o «sin tipo»."""
    banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    efectivo(session, dia=JUNIO_10, importe="25.50", direccion="incoming")
    cartera_alias = cartera(session)
    wallet_sin_alias = cartera(session)
    wallet_sin_alias.alias = ""
    con_tipo = cadena(
        session, cartera_alias, code="USDC_BASE", dia=JUNIO_10, importe="54", direccion="incoming"
    )
    sin_tipo = cadena(
        session, wallet_sin_alias, code="USDC_BASE", dia=JUNIO_9, importe="10", direccion="incoming"
    )
    cachear_tipo(session, JUNIO_10, "1.08")
    session.commit()
    servicio = _servicio(session, settings)

    por_id = {fila["id"]: fila for fila in servicio.list_candidate_details("incoming")}

    assert por_id["banco:1"]["cuenta"] == "Banco"
    assert por_id["banco:1"]["origen"] == "banco"
    assert por_id["banco:1"]["valor_eur"] == Decimal("100.00")
    assert por_id["efectivo:1"]["cuenta"] == "Efectivo"
    assert por_id["efectivo:1"]["origen"] == "efectivo"
    assert por_id["efectivo:1"]["valor_eur"] == Decimal("25.50")
    assert por_id[f"on-chain:{con_tipo.id}"]["cuenta"] == cartera_alias.alias
    assert por_id[f"on-chain:{con_tipo.id}"]["origen"] == "on-chain"
    assert por_id[f"on-chain:{con_tipo.id}"]["valor_eur"] == Decimal("50.00")
    abreviada = f"{wallet_sin_alias.address[:6]}…{wallet_sin_alias.address[-4:]}"
    assert por_id[f"on-chain:{sin_tipo.id}"]["cuenta"] == abreviada
    assert por_id[f"on-chain:{sin_tipo.id}"]["valor_eur"] is None


def test_resolucion_de_id_con_prefijo_y_numero_unico(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-53: acepta ids con prefijo de origen y números sueltos únicos entre los candidatos del lado."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="108",
        direccion="outgoing",
    )
    session.commit()
    servicio = _servicio(session, settings)

    assert servicio.resolve_candidate_id("incoming", f"banco:{entrada.id}") == {
        "resolution": ("bank", entrada.id),
        "id": f"banco:{entrada.id}",
        "matches": [],
    }
    assert servicio.resolve_candidate_id("outgoing", f"on-chain:{salida.id}") == {
        "resolution": ("chain", salida.id),
        "id": f"on-chain:{salida.id}",
        "matches": [],
    }
    assert servicio.resolve_candidate_id("incoming", str(entrada.id))["resolution"] == (
        "bank",
        entrada.id,
    )
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("chain", salida.id),
        )
    )
    assert link["profit_eur"] == Decimal("0.00")
    assert servicio.list_candidate_details("incoming") == []
    assert servicio.list_candidate_details("outgoing") == []


def test_resolucion_de_numero_suelto_ambiguo_ofrece_coincidencias(
    session: Session, settings: Settings
) -> None:
    """RF-53: un número compartido por dos orígenes no elige ninguno y devuelve los ids completos."""
    banco_tx = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    efectivo_mov = efectivo(session, dia=JUNIO_10, importe="50.00", direccion="incoming")
    session.commit()
    servicio = _servicio(session, settings)

    resultado = servicio.resolve_candidate_id("incoming", str(banco_tx.id))

    assert resultado["resolution"] is None
    assert resultado["id"] is None
    assert {fila["id"] for fila in resultado["matches"]} == {
        f"banco:{banco_tx.id}",
        f"efectivo:{efectivo_mov.id}",
    }
    assert all(
        "cuenta" in fila and "origen" in fila and "valor_eur" in fila
        for fila in resultado["matches"]
    )


@pytest.mark.parametrize(
    "texto",
    ["", "   ", "desconocido:3", "banco:", "banco:0", "banco:-3", "3abc", "banco:3:4"],
)
def test_resolucion_rechaza_ids_invalidos(session: Session, settings: Settings, texto: str) -> None:
    """CB-01: prefijo desconocido, id sin número o número no positivo no se resuelve."""
    banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    session.commit()

    resultado = _servicio(session, settings).resolve_candidate_id("incoming", texto)

    assert resultado == {"resolution": None, "id": None, "matches": []}


def test_resolucion_de_numero_sin_coincidencia_queda_sin_resolver(
    session: Session, settings: Settings
) -> None:
    """CB-02: un número suelto sin coincidencias no elige ningún movimiento."""
    banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    session.commit()

    resultado = _servicio(session, settings).resolve_candidate_id("incoming", "999")

    assert resultado == {"resolution": None, "id": None, "matches": []}


def test_id_con_prefijo_fuera_de_candidatos_se_rechaza_al_guardar(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-03: ya enlazado, de otro sentido o no elegible se resuelve por sintaxis y rechaza el
    servicio al guardar, con el error de dominio de siempre y sin estado pendiente."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    enlazada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    otra = banco(session, dia=JUNIO_10, importe="60.00", direccion="incoming")
    libre = banco(session, dia=JUNIO_10, importe="70.00", direccion="incoming")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="108",
        direccion="outgoing",
    )
    pendiente = banco(
        session, dia=JUNIO_10, importe="20.00", direccion="incoming", estado="pending"
    )
    session.commit()
    servicio = _servicio(session, settings)
    servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", enlazada.id),
            salida=movimiento_enlace("chain", salida.id),
        )
    )
    session.commit()

    assert servicio.resolve_candidate_id("incoming", f"banco:{enlazada.id}")["resolution"] == (
        "bank",
        enlazada.id,
    )
    with pytest.raises(DomainError) as ya_enlazado:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", enlazada.id),
                salida=movimiento_enlace("chain", salida.id),
            )
        )
    assert _codigo(ya_enlazado) == "MOVIMIENTO_YA_ENLAZADO"

    assert servicio.resolve_candidate_id("outgoing", f"banco:{otra.id}")["resolution"] == (
        "bank",
        otra.id,
    )
    with pytest.raises(DomainError) as sentido:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", libre.id),
                salida=movimiento_enlace("bank", otra.id),
            )
        )
    assert _codigo(sentido) == "MOVIMIENTO_NO_VALIDO"

    assert servicio.resolve_candidate_id("incoming", f"banco:{pendiente.id}")["resolution"] == (
        "bank",
        pendiente.id,
    )
    with pytest.raises(DomainError) as no_valido:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", pendiente.id),
                salida=movimiento_enlace("chain", salida.id),
            )
        )
    assert _codigo(no_valido) == "MOVIMIENTO_NO_VALIDO"
    assert len(session.scalars(select(TransferLink)).all()) == 1


def test_detalle_sin_tipo_no_escribe_tipos_y_el_alta_lo_rechaza(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-04: «sin tipo» sin red ni fila nueva en exchange_rates; el alta sigue rechazando."""
    instalar_tipos({})
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    sin_tipo = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="100",
        direccion="outgoing",
    )
    session.commit()
    antes = session.scalars(select(ExchangeRate)).all()
    servicio = _servicio(session, settings)

    filas = servicio.list_candidate_details("outgoing")

    assert len(filas) == 1
    assert filas[0]["valor_eur"] is None
    assert session.scalars(select(ExchangeRate)).all() == antes

    with pytest.raises(DomainError) as exc:
        servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", sin_tipo.id),
            )
        )
    assert _codigo(exc) == "SIN_TIPO_EUR"
    assert session.scalars(select(TransferLink)).all() == []
