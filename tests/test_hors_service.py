"""Tests de la mise hors service et de la remise en service d'une ambulance."""

from fastapi.testclient import TestClient


def _modifier(client: TestClient, ambulance_id: str, en_service: bool):
    return client.patch(f"/ambulances/{ambulance_id}", json={"in_service": en_service})


def _appeler(client: TestClient, priorite: str = "routine") -> dict:
    corps = {"patient": "Leila", "location": "Menzah 6", "priority": priorite}
    return client.post("/calls", json=corps).json()


def test_une_ambulance_hors_service_ne_recoit_aucun_appel(client: TestClient, ambulance):
    response = _modifier(client, ambulance["id"], False)
    assert response.status_code == 200
    assert response.json()["status"] == "out_of_service"
    assert _appeler(client)["ambulance_id"] is None


def test_la_remise_en_service_sert_l_appel_le_plus_urgent(client: TestClient, ambulance):
    _modifier(client, ambulance["id"], False)
    routine = _appeler(client)
    critique = _appeler(client, "critical")

    response = _modifier(client, ambulance["id"], True)

    assert response.json()["status"] == "dispatched"
    assert client.get(f"/calls/{critique['id']}").json()["ambulance_id"] == ambulance["id"]
    assert client.get(f"/calls/{routine['id']}").json()["ambulance_id"] is None


def test_une_ambulance_en_intervention_ne_peut_pas_etre_retiree(client: TestClient, ambulance):
    _appeler(client)
    assert _modifier(client, ambulance["id"], False).status_code == 409


def test_une_ambulance_inconnue_renvoie_404(client: TestClient):
    assert _modifier(client, "introuvable", False).status_code == 404
