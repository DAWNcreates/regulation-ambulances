"""Pilote l'API de bout en bout, pour la démonstration ou pour alimenter les
tableaux de bord en trafic.

Bibliothèque standard uniquement : le script tourne contre n'importe quel
déploiement sans rien installer.

    python scripts/demo.py                       # démonstration commentée
    python scripts/demo.py --traffic 300         # 300 requêtes aléatoires
    python scripts/demo.py --url http://localhost:8080
"""

import argparse
import json
import random
import urllib.error
import urllib.request

TIMEOUT = 5


def call_api(base: str, method: str, path: str, body: dict | None = None):
    """Client JSON minimal. Renvoie (statut, corps analysé)."""
    url = f"{base}{path}"
    # urlopen accepterait file:// ou un schéma exotique passé via --url ; on
    # restreint à HTTP(S) pour que les noqa ci-dessous soient honnêtes.
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"URL non HTTP refusée : {url!r}")

    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - schéma vérifié au-dessus
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        # nosemgrep - le schéma est restreint à HTTP(S) par le garde ci-dessus
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310
            raw = response.read().decode()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        return exc.code, (json.loads(raw) if raw else None)


def etape(titre: str) -> None:
    print(f"\n\033[1m{titre}\033[0m")


def demonstration(base: str) -> None:
    etape("1. Enregistrement d'une seule ambulance")
    _, unit = call_api(base, "POST", "/ambulances", {"callsign": "AMB-01", "base": "Ariana"})
    print(f"   {unit['callsign']} enregistrée, statut={unit['status']}")

    etape("2. Un appel critique arrive - un véhicule est libre, affectation immédiate")
    _, first = call_api(
        base,
        "POST",
        "/calls",
        {"patient": "Hedi", "location": "Kram", "priority": "critical"},
    )
    print(f"   appel {first['id'][:8]} -> ambulance {first['ambulance_id'][:8]}")

    etape("3. Deux autres appels arrivent alors que le seul véhicule est pris")
    _, routine = call_api(
        base,
        "POST",
        "/calls",
        {"patient": "Nour", "location": "Mourouj", "priority": "routine"},
    )
    _, critical = call_api(
        base,
        "POST",
        "/calls",
        {"patient": "Rania", "location": "Bardo", "priority": "critical"},
    )
    print(
        f"   appel routine  {routine['id'][:8]} -> en attente "
        f"(ambulance_id={routine['ambulance_id']})"
    )
    print(
        f"   appel critique {critical['id'][:8]} -> en attente "
        f"(ambulance_id={critical['ambulance_id']})"
    )
    print(f"   /ready indique : {call_api(base, 'GET', '/ready')[1]}")

    etape("4. Clôture du premier appel - le véhicule libéré doit prendre le CRITIQUE")
    call_api(base, "POST", f"/calls/{first['id']}/complete")
    _, routine_now = call_api(base, "GET", f"/calls/{routine['id']}")
    _, critical_now = call_api(base, "GET", f"/calls/{critical['id']}")
    print(f"   routine  {routine['id'][:8]} : ambulance_id={routine_now['ambulance_id']}")
    print(
        f"   critique {critical['id'][:8]} : ambulance_id={str(critical_now['ambulance_id'])[:8]}"
    )
    assert critical_now["ambulance_id"] is not None, "l'appel critique aurait dû être affecté"
    assert routine_now["ambulance_id"] is None, "l'appel routine devrait encore attendre"
    print(
        "   \033[32mOK\033[0m file de priorité respectée : le critique est passé "
        "devant le routine plus ancien"
    )

    etape("5. Gestion des erreurs")
    missing = call_api(base, "GET", "/calls/introuvable")[0]
    repeat = call_api(base, "POST", f"/calls/{first['id']}/complete")[0]
    bad = call_api(base, "POST", "/ambulances", {"callsign": "A", "base": "Tunis"})[0]
    print(f"   GET /calls/introuvable      -> {missing} (attendu 404)")
    print(f"   POST clôture en double      -> {repeat} (attendu 409)")
    print(f"   POST /ambulances callsign=A -> {bad} (attendu 422, min_length)")


def trafic(base: str, count: int) -> None:
    """Requêtes aléatoires pour que les panneaux Grafana aient de la matière."""
    etape(f"Génération de {count} requêtes aléatoires")
    priorites = ["critical", "urgent", "routine"]
    lieux = ["Ariana", "Kram", "Bardo", "Mourouj", "Marsa", "Lac 2"]
    crees: list[str] = []
    for i in range(count):
        tirage = random.random()
        if tirage < 0.35:
            _, call = call_api(
                base,
                "POST",
                "/calls",
                {
                    "patient": f"Patient-{i:03d}",
                    "location": random.choice(lieux),
                    "priority": random.choice(priorites),
                },
            )
            if call:
                crees.append(call["id"])
        elif tirage < 0.55:
            call_api(base, "GET", "/calls")
        elif tirage < 0.70:
            call_api(base, "GET", "/ambulances")
        elif tirage < 0.85 and crees:
            call_api(base, "GET", f"/calls/{random.choice(crees)}")
        elif tirage < 0.95 and crees:
            call_api(base, "POST", f"/calls/{random.choice(crees)}/complete")
        else:
            call_api(base, "GET", "/calls/volontairement-absent")  # produit des 404

    print(f"   terminé - ouvrez Grafana et Jaeger pour voir le signal de {count} requêtes")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000", help="URL de base de l'API")
    parser.add_argument("--traffic", type=int, default=0, help="requêtes aléatoires en plus")
    parser.add_argument("--skip-walkthrough", action="store_true", help="passer la démo")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    status, _ = call_api(base, "GET", "/health")
    if status != 200:
        raise SystemExit(f"L'API sur {base} ne répond pas correctement (HTTP {status})")
    print(f"Connecté à {base}")

    if not args.skip_walkthrough:
        demonstration(base)
    if args.traffic:
        trafic(base, args.traffic)


if __name__ == "__main__":
    main()
