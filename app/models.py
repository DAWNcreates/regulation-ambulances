"""Schémas de requête et de réponse de l'API de régulation."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class Priority(str, Enum):
    """Catégorie de triage. RANK ci-dessous décide qui obtient le prochain
    véhicule libre."""

    CRITICAL = "critical"
    URGENT = "urgent"
    ROUTINE = "routine"


class UnitStatus(str, Enum):
    AVAILABLE = "available"
    DISPATCHED = "dispatched"
    OUT_OF_SERVICE = "out_of_service"


# Rang de priorité : plus la valeur est basse, plus l'appel passe en premier.
RANK: dict[Priority, int] = {
    Priority.CRITICAL: 0,
    Priority.URGENT: 1,
    Priority.ROUTINE: 2,
}


class AmbulanceIn(BaseModel):
    callsign: str = Field(min_length=2, max_length=16, examples=["AMB-01"])
    base: str = Field(min_length=2, max_length=64, examples=["Ariana"])


class Ambulance(AmbulanceIn):
    id: str
    status: UnitStatus = UnitStatus.AVAILABLE


class ServiceIn(BaseModel):
    in_service: bool = Field(description="false : hors service, true : de nouveau disponible")


class CallIn(BaseModel):
    patient: str = Field(min_length=2, max_length=64, examples=["M. Ben Salah"])
    location: str = Field(min_length=2, max_length=128, examples=["12 Rue de Rome"])
    priority: Priority = Priority.ROUTINE


class Call(CallIn):
    id: str
    created_at: datetime
    ambulance_id: str | None = None
    completed: bool = False
