"""Tests des métriques métier exposées sur /metrics."""

from fastapi.testclient import TestClient


def test_les_metriques_suivent_le_parc_et_la_file(client: TestClient, ambulance):
    corps = {"patient": "Leila", "location": "Menzah 6", "priority": "critical"}
    client.post("/calls", json=corps)  # prend la seule ambulance
    client.post("/calls", json=corps)  # reste en attente

    texte = client.get("/metrics").text

    assert 'regulation_ambulances{statut="available"} 0.0' in texte
    assert 'regulation_ambulances{statut="dispatched"} 1.0' in texte
    assert 'regulation_appels_en_attente{priorite="critical"} 1.0' in texte


def test_les_metriques_valent_zero_sans_donnees(client: TestClient):
    texte = client.get("/metrics").text
    assert 'regulation_ambulances{statut="available"} 0.0' in texte
    assert 'regulation_appels_en_attente{priorite="routine"} 0.0' in texte
