# API de régulation des ambulances

Une petite API REST qui affecte des appels d'urgence à un parc d'ambulances
selon la priorité de triage, construite de bout en bout avec les pratiques
DevOps : conteneurisation, CI/CD, observabilité, analyses de sécurité et
déploiement Kubernetes.

[![CI/CD](https://github.com/DAWNcreates/regulation-ambulances/actions/workflows/ci.yml/badge.svg)](https://github.com/DAWNcreates/regulation-ambulances/actions/workflows/ci.yml)

> Remplacez `DAWNcreates/regulation-ambulances` dans le badge ci-dessus par votre chemin
> GitHub une fois le dépôt créé.

---

## Ce que fait le service

Les ambulances s'enregistrent et démarrent à l'état `available`. Quand un
appel d'urgence arrive, il est trié en `critical`, `urgent` ou `routine` :

- Si un véhicule est libre, l'appel est affecté immédiatement.
- Si tous les véhicules sont pris, l'appel entre dans une file de priorité.
- À la clôture d'un appel, son ambulance est libérée et reçoit aussitôt
  l'appel **le plus urgent** en attente, et non simplement le plus ancien.

C'est cette dernière règle qui mérite une relecture attentive : un appel
`critical` arrivé tardivement passe devant un appel `routine` qui attend
depuis plus longtemps. Voir `_waiting()` et `_dispatch_next()` dans
[`app/main.py`](app/main.py).

## Architecture

```mermaid
flowchart LR
    client["Client / curl"] -->|HTTP| api["FastAPI<br/>ambulance-dispatch"]
    api -->|"collecte /metrics"| prom["Prometheus"]
    api -->|"spans OTLP/HTTP"| jaeger["Jaeger"]
    api -->|"journaux JSON sur stdout"| logs["Journaux conteneur"]
    prom --> graf["Grafana<br/>tableau de bord"]
    jaeger --> graf
```

| Préoccupation | Outil |
|---|---|
| Framework API | FastAPI + Pydantic v2 |
| Métriques | `prometheus-fastapi-instrumentator` → Prometheus → Grafana |
| Journaux | `logging` standard avec formateur JSON, corrélé aux traces |
| Traces | SDK OpenTelemetry → OTLP/HTTP → Jaeger |
| Conteneur | Dockerfile multi-étapes, sans privilèges, `python:3.11-slim` |
| Orchestration | Kubernetes (kind / minikube), Kustomize |
| CI/CD | GitHub Actions |
| SAST | Bandit, Semgrep, pip-audit, Trivy |
| DAST | OWASP ZAP (`zap-api-scan` piloté par la spécification OpenAPI) |

## Organisation du dépôt

```
app/
  main.py        routes et logique de régulation   (le service)
  models.py      schémas Pydantic requête/réponse
  telemetry.py   câblage journaux / métriques / traces
tests/           suite pytest (12 tests)
k8s/             manifestes Kubernetes + kustomization
observability/   config Prometheus, sources et tableau de bord Grafana
scripts/         script de démonstration et de génération de trafic
.github/         chaîne CI/CD, gabarits d'issue et de PR
.zap/            réglage des règles ZAP pour l'analyse DAST
```

Le sujet limite la logique métier à 150 lignes. Comptes actuels :

| Fichier | Lignes totales | Lignes de code |
|---|---|---|
| `app/main.py` | 128 | 98 |
| `app/models.py` | 52 | 34 |

Le câblage d'observabilité est dans `app/telemetry.py` : il est ainsi évalué
au titre de l'observabilité plutôt que décompté du budget métier, et il peut
être relu séparément.

> **Langue.** Les commentaires, la documentation, les journaux et les
> messages sont en français. Les identifiants du code et les valeurs
> transmises par l'API (`"critical"`, `"available"`) restent en anglais :
> c'est le contrat technique de l'API et la convention habituelle.

---

## Lancer le projet

### 1. En local, sans conteneur

```bash
python -m venv .venv
source .venv/bin/activate        # Windows : .venv\Scripts\activate
pip install -r requirements-dev.txt

uvicorn app.main:app --reload
```

Documentation interactive : <http://localhost:8000/docs>

### 2. Tests, style et analyses

```bash
pytest                                   # 12 tests, rapport de couverture
ruff check .                             # analyse de style
ruff format --check .                    # formatage
bandit -c pyproject.toml -r app          # SAST
pip-audit -r requirements.txt            # CVE des dépendances
```

### 3. Docker

```bash
docker build -t ambulance-dispatch:local .
docker run --rm -p 8000:8000 ambulance-dispatch:local
```

L'image est multi-étapes : les outils de compilation restent dans l'étape de
construction, et l'étape d'exécution tourne sous l'utilisateur sans
privilèges `app` (uid 1001).

### 4. Pile complète avec Compose

```bash
docker compose up --build
```

| Service | URL |
|---|---|
| Documentation API | <http://localhost:8000/docs> |
| Prometheus | <http://localhost:9090> |
| Grafana | <http://localhost:3000> (lecture anonyme) |
| Jaeger | <http://localhost:16686> |

Générez du trafic avec `python scripts/demo.py --traffic 200`, puis ouvrez le
tableau de bord **Régulation des ambulances — Vue d'ensemble** dans Grafana et le
service `ambulance-dispatch` dans Jaeger.

Si l'un de ces ports est déjà occupé sur votre machine, copiez
`.env.example` vers `.env` et ne changez que les ports nécessaires : Compose
le lit automatiquement et les valeurs par défaut restent inchangées pour
tout le monde.

### 5. Kubernetes

```bash
kind create cluster --name ambulance        # ou : minikube start
docker build -t ambulance-dispatch:local .
kind load docker-image ambulance-dispatch:local --name ambulance
#   minikube : minikube image load ambulance-dispatch:local

kubectl apply -k k8s/
kubectl -n ambulance rollout status deploy/ambulance-dispatch
kubectl -n ambulance port-forward svc/ambulance-dispatch 8080:80
```

Puis ouvrez <http://localhost:8080/health>. Les traces sont écrites dans les
journaux des pods
(`kubectl -n ambulance logs -l app.kubernetes.io/name=ambulance-dispatch`)
car aucun collecteur n'est déployé dans le cluster ; passez
`OTEL_TRACES_EXPORTER` à `otlp` et renseignez `OTEL_EXPORTER_OTLP_ENDPOINT`
dans `k8s/01-configmap.yaml` pour les envoyer ailleurs.

Le déploiement tourne en 2 répliques, abandonne toutes les capacités Linux,
utilise un système de fichiers racine en lecture seule et déclare deux sondes
distinctes, vivacité (`/health`) et disponibilité (`/ready`), avec des
requests et limits CPU/mémoire.

---

## Référence de l'API

URL de base : `http://localhost:8000`

| Méthode | Chemin | Rôle |
|---|---|---|
| `GET` | `/health` | Sonde de vivacité |
| `GET` | `/ready` | Sonde de disponibilité, taille du parc et de la file |
| `GET` | `/metrics` | Métriques Prometheus |
| `POST` | `/ambulances` | Enregistrer un véhicule |
| `GET` | `/ambulances` | Lister le parc |
| `POST` | `/calls` | Enregistrer un appel (affectation automatique) |
| `GET` | `/calls` | Lister les appels ; filtres `?priority=` et `?pending=true` |
| `GET` | `/calls/{id}` | Consulter un appel |
| `POST` | `/calls/{id}/complete` | Clôturer un appel et libérer son ambulance |

### Exemples

```bash
# Enregistrer une ambulance
curl -X POST http://localhost:8000/ambulances \
  -H 'Content-Type: application/json' \
  -d '{"callsign":"AMB-01","base":"Ariana"}'

# Un appel critique : affecté immédiatement
curl -X POST http://localhost:8000/calls \
  -H 'Content-Type: application/json' \
  -d '{"patient":"Hedi","location":"Kram","priority":"critical"}'

# Un second appel doit attendre : le seul véhicule est pris
curl -X POST http://localhost:8000/calls \
  -H 'Content-Type: application/json' \
  -d '{"patient":"Nour","location":"Mourouj","priority":"routine"}'

# Seulement les appels ouverts
curl 'http://localhost:8000/calls?pending=true'

# Clôturer le premier appel : son véhicule est libéré puis réaffecté
curl -X POST http://localhost:8000/calls/<ID_APPEL>/complete
```

La validation est assurée par Pydantic : un indicatif de moins de deux
caractères ou une priorité inconnue renvoie `422`. Un identifiant d'appel
inconnu renvoie `404`, et clôturer un appel déjà clos renvoie `409`.

---

## Observabilité

**Métriques** — `/metrics` expose, étiquetées par `handler`, `method` et
`status` :

- `http_requests_total` — compteur de requêtes
- `http_request_duration_seconds_bucket` — histogramme de latence (p95)
- `http_request_size_bytes` / `http_response_size_bytes`

Les chemins conservent leur forme de gabarit (`/calls/{call_id}`) : les
identifiants ne deviennent jamais des valeurs d'étiquette et la cardinalité
reste bornée.

Les tranches de latence par endpoint sont fixées explicitement dans
`app/telemetry.py` (2,5 ms à 5 s). Le défaut de la bibliothèque,
`(0.1, 0.5, 1)`, est trop grossier pour un service qui répond en quelques
millisecondes : toutes les requêtes tombent dans la première tranche et le
p95 annonce un ~95 ms dénué de sens pour chaque endpoint.

**Journaux** — chaque ligne est un objet JSON unique sur stdout :

```json
{"timestamp":"2026-12-31T13:02:43+0100","level":"INFO","logger":"app.main",
 "service":"ambulance-dispatch","version":"1.0.0","message":"appel_affecte",
 "trace_id":"07757a7cd72bd473a77c1841bc52b8fe","span_id":"a71a3fdcb671002b",
 "appel_id":"...","indicatif":"AMB-01"}
```

`trace_id` et `span_id` proviennent du span actif : une trace ouverte dans
Jaeger et les lignes de journal qu'elle a produites se joignent sur
`trace_id`.

**Traces** — FastAPI est instrumenté automatiquement (un span serveur par
requête, propagation W3C `traceparent`), auquel s'ajoute un span manuel
`regulation.affectation` portant `appel.priorite` et `regulation.affectee` :
une trace montre non seulement que la régulation a tourné, mais pourquoi elle
a affecté ou mis en attente. L'exportateur se choisit avec la variable
standard `OTEL_TRACES_EXPORTER` (`otlp` / `console` / `none`).

### Configuration

| Variable | Défaut | Rôle |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Niveau de journalisation |
| `OTEL_SERVICE_NAME` | `ambulance-dispatch` | Nom du service |
| `SERVICE_VERSION` | `1.0.0` | Version sur les spans et journaux |
| `OTEL_TRACES_EXPORTER` | auto | `otlp`, `console` ou `none` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | *(vide)* | URL du collecteur |

---

## Sécurité

| Couche | Outil | Où |
|---|---|---|
| Code source Python | **Bandit** | job `sast`, SARIF vers l'onglet Security |
| Motifs et règles OWASP | **Semgrep** (`p/python`, `p/security-audit`) | job `sast` |
| Dépendances | **pip-audit** | job `sast` |
| Image conteneur | **Trivy** (HIGH/CRITICAL) | job `build` |
| API en fonctionnement | **OWASP ZAP** `zap-api-scan` | job `dast` |

L'analyse DAST est pilotée par le document `/openapi.json` du service :
chaque endpoint documenté est sondé, y compris les corps POST qu'un robot
d'exploration ne saurait pas construire. Le réglage des règles est dans
[`.zap/rules.tsv`](.zap/rules.tsv), où chaque exclusion porte sa raison.

Durcissement déjà en place : utilisateur sans privilèges, racine en lecture
seule, toutes les capacités abandonnées, `allowPrivilegeEscalation: false`,
versions de dépendances figées et aucun secret dans le dépôt.

## CI/CD

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) s'exécute sur chaque
pull request et sur les pushes vers `main` :

```
lint-and-test ─┐
               ├─> build (Trivy + test de fumée) ─┬─> dast (ZAP)
sast ──────────┘                                  └─> deploy (kind + vérif)
```

1. **lint-and-test** — Ruff (style et formatage), pytest avec couverture.
2. **sast** — Bandit, Semgrep et pip-audit ; SARIF vers l'onglet Security.
3. **build** — image multi-étapes, analyse Trivy, test de fumée sur le
   conteneur. Publication vers GHCR **uniquement** sur `main` : les builds de
   PR sont vérifiés mais jamais publiés.
4. **dast** — démarre le conteneur, injecte des données, lance ZAP.
5. **deploy** — crée un cluster kind, applique `k8s/`, attend le déploiement
   et vérifie le service via un port-forward. En cas d'échec, l'état des pods
   et leurs journaux sont affichés.

L'image publiée arrive sur `ghcr.io/dawncreates/regulation-ambulances:latest`. GHCR ne
demande aucun secret supplémentaire : le `GITHUB_TOKEN` intégré suffit. Pour
utiliser Docker Hub, ajoutez les secrets `DOCKERHUB_USERNAME` /
`DOCKERHUB_TOKEN` et changez le registre dans le bloc `env` du workflow.

## Limites connues

- **État en mémoire.** Il est propre à chaque réplique et perdu au
  redémarrage. Avec les 2 répliques de `k8s/02-deployment.yaml`, deux
  requêtes successives peuvent atteindre des pods différents et voir des
  parcs différents. La vraie correction est Redis ou Postgres ; c'est écarté
  volontairement pour rester dans le budget de 150 lignes.
- **Aucune authentification.** Tous les endpoints sont publics.
- **Le HPA exige metrics-server**, que kind n'installe pas par défaut.
