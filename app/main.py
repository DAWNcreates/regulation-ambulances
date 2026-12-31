"""API de régulation des ambulances : parc, file de triage et affectation."""

import uuid
from datetime import UTC, datetime
from threading import RLock

from fastapi import FastAPI, HTTPException, status

from app.models import (
    RANK,
    Ambulance,
    AmbulanceIn,
    Call,
    CallIn,
    Priority,
    ServiceIn,
    UnitStatus,
)
from app.telemetry import get_logger, get_tracer, instrument

log = get_logger(__name__)
tracer = get_tracer(__name__)

# Stockage en mémoire : l'état est propre à chaque réplique et volontairement
# éphémère (voir RAPPORT.md).
FLEET: dict[str, Ambulance] = {}
CALLS: dict[str, Call] = {}
# FastAPI exécute ces routes dans plusieurs threads : sans verrou, deux appels
# simultanés pourraient réserver la même ambulance.
LOCK = RLock()

app = FastAPI(title="API de régulation des ambulances", version="1.0.0")
instrument(app)


def _waiting() -> list[Call]:
    """Appels non affectés et non terminés : du plus urgent au plus ancien."""
    queue = [c for c in CALLS.values() if c.ambulance_id is None and not c.completed]
    return sorted(queue, key=lambda c: (RANK[c.priority], c.created_at))


def _dispatch(call: Call) -> Ambulance | None:
    """Réserve une ambulance libre pour `call`, si le parc en a une."""
    with tracer.start_as_current_span("regulation.affectation") as span:
        span.set_attribute("appel.id", call.id)
        span.set_attribute("appel.priorite", call.priority.value)
        unit = next((a for a in FLEET.values() if a.status is UnitStatus.AVAILABLE), None)
        span.set_attribute("regulation.affectee", unit is not None)
        if unit is None:
            log.warning("appel_mis_en_attente", extra={"appel_id": call.id})
            return None
        unit.status = UnitStatus.DISPATCHED
        call.ambulance_id = unit.id
        span.set_attribute("ambulance.indicatif", unit.callsign)
        log.info("appel_affecte", extra={"appel_id": call.id, "indicatif": unit.callsign})
        return unit


def _dispatch_next() -> None:
    """Confie un véhicule libéré à l'appel en attente le plus prioritaire."""
    queue = _waiting()
    if queue:
        _dispatch(queue[0])


@app.get("/health", tags=["exploitation"], summary="Sonde de vivacité")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready", tags=["exploitation"], summary="Sonde de disponibilité")
def ready() -> dict[str, object]:
    with LOCK:
        return {"status": "ready", "fleet": len(FLEET), "waiting": len(_waiting())}


@app.post("/ambulances", status_code=status.HTTP_201_CREATED, tags=["parc"])
def register_ambulance(payload: AmbulanceIn) -> Ambulance:
    """Ajoute un véhicule au parc, puis lui confie l'appel le plus urgent."""
    unit = Ambulance(id=str(uuid.uuid4()), **payload.model_dump())
    with LOCK:
        FLEET[unit.id] = unit
        log.info("ambulance_enregistree", extra={"indicatif": unit.callsign})
        _dispatch_next()
    return unit


@app.get("/ambulances", tags=["parc"])
def list_ambulances() -> list[Ambulance]:
    return list(FLEET.values())


@app.patch("/ambulances/{ambulance_id}", tags=["parc"])
def set_in_service(ambulance_id: str, payload: ServiceIn) -> Ambulance:
    """Met un véhicule hors service (panne, entretien) ou le remet en service."""
    unit = FLEET.get(ambulance_id)
    if unit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ambulance introuvable")
    with LOCK:
        if unit.status is UnitStatus.DISPATCHED:
            raise HTTPException(status.HTTP_409_CONFLICT, "ambulance en intervention")
        unit.status = UnitStatus.AVAILABLE if payload.in_service else UnitStatus.OUT_OF_SERVICE
        log.info(
            "ambulance_modifiee",
            extra={"indicatif": unit.callsign, "statut": unit.status.value},
        )
        if payload.in_service:
            _dispatch_next()
    return unit


@app.post("/calls", status_code=status.HTTP_201_CREATED, tags=["appels"])
def create_call(payload: CallIn) -> Call:
    """Enregistre un appel d'urgence et l'affecte si un véhicule est libre."""
    call = Call(id=str(uuid.uuid4()), created_at=datetime.now(UTC), **payload.model_dump())
    with LOCK:
        CALLS[call.id] = call
        log.info("appel_recu", extra={"appel_id": call.id, "priorite": call.priority.value})
        _dispatch(call)
    return call


@app.get("/calls", tags=["appels"])
def list_calls(priority: Priority | None = None, pending: bool = False) -> list[Call]:
    """Liste les appels du plus récent au plus ancien ; filtres facultatifs
    par priorité ou sur les seuls appels ouverts."""
    calls = list(CALLS.values())
    if priority is not None:
        calls = [c for c in calls if c.priority is priority]
    if pending:
        calls = [c for c in calls if not c.completed]
    return sorted(calls, key=lambda c: c.created_at, reverse=True)


@app.get("/calls/{call_id}", tags=["appels"])
def get_call(call_id: str) -> Call:
    call = CALLS.get(call_id)
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "appel introuvable")
    return call


@app.post("/calls/{call_id}/complete", tags=["appels"])
def complete_call(call_id: str) -> Call:
    """Clôt un appel, libère son ambulance et la réaffecte à la file."""
    call = get_call(call_id)
    with LOCK:
        if call.completed:
            raise HTTPException(status.HTTP_409_CONFLICT, "appel déjà clôturé")
        call.completed = True
        unit = FLEET.get(call.ambulance_id or "")
        if unit is not None:
            unit.status = UnitStatus.AVAILABLE
        log.info("appel_termine", extra={"appel_id": call.id})
        _dispatch_next()
    return call
