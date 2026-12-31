"""Tests de bout en bout de l'API de régulation, via la couche HTTP."""

from fastapi.testclient import TestClient

# --- endpoints d'exploitation --------------------------------------------


def test_health_repond_ok(client: TestClient):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_expose_la_taille_du_parc_et_de_la_file(client: TestClient, ambulance):
    client.post("/calls", json={"patient": "Amine", "location": "Lac 2"})
    body = client.get("/ready").json()
    assert body["status"] == "ready"
    assert body["fleet"] == 1
    assert body["waiting"] == 0  # le seul appel a été affecté immédiatement


def test_metrics_expose_le_format_prometheus(client: TestClient):
    client.get("/health")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_request_duration_seconds" in response.text


# --- parc de véhicules ----------------------------------------------------


def test_ambulance_enregistree_est_disponible(client: TestClient):
    response = client.post("/ambulances", json={"callsign": "AMB-07", "base": "Tunis"})
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "available"
    assert body["callsign"] == "AMB-07"
    assert body["id"]


def test_indicatif_trop_court_est_refuse(client: TestClient):
    response = client.post("/ambulances", json={"callsign": "A", "base": "Tunis"})
    assert response.status_code == 422


# --- régulation -----------------------------------------------------------


def test_appel_affecte_quand_un_vehicule_est_libre(client: TestClient, ambulance):
    response = client.post(
        "/calls",
        json={"patient": "Leila", "location": "Menzah 6", "priority": "critical"},
    )
    assert response.status_code == 201
    assert response.json()["ambulance_id"] == ambulance["id"]
    assert client.get("/ambulances").json()[0]["status"] == "dispatched"


def test_appel_mis_en_attente_quand_aucun_vehicule_libre(client: TestClient):
    response = client.post("/calls", json={"patient": "Youssef", "location": "Bardo"})
    assert response.status_code == 201
    assert response.json()["ambulance_id"] is None
    assert client.get("/ready").json()["waiting"] == 1


def test_enregistrer_un_vehicule_vide_la_file_dattente(client: TestClient):
    call = client.post("/calls", json={"patient": "Sana", "location": "Marsa"}).json()
    assert call["ambulance_id"] is None

    client.post("/ambulances", json={"callsign": "AMB-02", "base": "Marsa"})

    assert client.get(f"/calls/{call['id']}").json()["ambulance_id"] is not None


def test_cloturer_un_appel_libere_le_vehicule_pour_le_plus_urgent(client: TestClient, ambulance):
    first = client.post("/calls", json={"patient": "Hedi", "location": "Ettadhamen"}).json()
    routine = client.post(
        "/calls", json={"patient": "Nour", "location": "Mourouj", "priority": "routine"}
    ).json()
    critical = client.post(
        "/calls", json={"patient": "Rania", "location": "Kram", "priority": "critical"}
    ).json()

    # Une seule ambulance existe : les deux appels suivants attendent.
    assert routine["ambulance_id"] is None and critical["ambulance_id"] is None

    client.post(f"/calls/{first['id']}/complete")

    # Le véhicule libéré doit aller à l'appel critique, pas au routine plus ancien.
    assert client.get(f"/calls/{critical['id']}").json()["ambulance_id"] == ambulance["id"]
    assert client.get(f"/calls/{routine['id']}").json()["ambulance_id"] is None


# --- consultation et erreurs ----------------------------------------------


def test_liste_des_appels_filtre_par_priorite_et_par_statut(client: TestClient, ambulance):
    client.post(
        "/calls",
        json={"patient": "Hedi", "location": "Ettadhamen", "priority": "critical"},
    )
    done = client.post("/calls", json={"patient": "Nour", "location": "Mourouj"}).json()
    client.post(f"/calls/{done['id']}/complete")

    assert len(client.get("/calls").json()) == 2
    assert len(client.get("/calls", params={"priority": "critical"}).json()) == 1
    assert len(client.get("/calls", params={"pending": True}).json()) == 1


def test_appel_inconnu_renvoie_404(client: TestClient):
    assert client.get("/calls/introuvable").status_code == 404


def test_cloturer_deux_fois_renvoie_409(client: TestClient, ambulance):
    call = client.post("/calls", json={"patient": "Hedi", "location": "Kram"}).json()
    assert client.post(f"/calls/{call['id']}/complete").status_code == 200
    assert client.post(f"/calls/{call['id']}/complete").status_code == 409
