"""Vérifie que des requêtes simultanées ne réservent pas la même ambulance."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from app import main


class _SpanLent:
    """Ralentit l'affectation entre le choix du véhicule et sa réservation,
    pour que la concurrence se produise à chaque exécution."""

    def set_attribute(self, _cle: str, _valeur: object) -> None:
        time.sleep(0.01)


class _TraceurLent:
    @contextmanager
    def start_as_current_span(self, _nom: str):
        yield _SpanLent()


def test_deux_appels_simultanes_ne_partagent_pas_une_ambulance(
    client: TestClient, ambulance, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(main, "tracer", _TraceurLent())

    def appeler(numero: int) -> str | None:
        corps = {"patient": f"Patient {numero}", "location": "Tunis"}
        return client.post("/calls", json=corps).json()["ambulance_id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        affectations = list(pool.map(appeler, range(4)))

    assert affectations.count(ambulance["id"]) == 1
    assert affectations.count(None) == 3
