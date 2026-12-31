"""Fixtures partagées. Le service garde son état dans des dictionnaires de
module : chaque test part donc d'un parc et d'un journal d'appels vides."""

import os

# Doit être défini avant l'import de app.main : cela décide de l'exportateur
# de spans installé. Sans cela, le processeur par lots écrit en arrière-plan
# sur une sortie standard que pytest a déjà fermée.
os.environ.setdefault("OTEL_TRACES_EXPORTER", "none")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import CALLS, FLEET, app  # noqa: E402


@pytest.fixture(autouse=True)
def _etat_propre():
    FLEET.clear()
    CALLS.clear()
    yield
    FLEET.clear()
    CALLS.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def ambulance(client: TestClient):
    """Une ambulance enregistrée et disponible."""
    return client.post("/ambulances", json={"callsign": "AMB-01", "base": "Ariana"}).json()
