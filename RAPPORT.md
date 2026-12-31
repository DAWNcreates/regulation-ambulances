# API de régulation des ambulances — Rapport de projet

## 1. Ce qui a été construit

Une API REST qui affecte des appels d'urgence à un parc d'ambulances. Les
véhicules s'enregistrent et démarrent `available` ; les appels entrants sont
triés en `critical`, `urgent` ou `routine`. Un appel est affecté
immédiatement si un véhicule est libre, sinon il entre dans une file de
priorité. À la clôture d'un appel, son ambulance est libérée et reçoit
**l'appel en attente le plus urgent**, et non le plus ancien : un appel
`critical` arrivé tard passe donc devant un `routine` qui patiente depuis
plus longtemps.

Le service tient en 128 lignes dans `app/main.py` (98 lignes de code), plus
52 lignes de schémas Pydantic dans `app/models.py` : on reste dans le budget
de 150 lignes. Le câblage d'observabilité est isolé dans `app/telemetry.py`
pour être relu séparément plutôt que mêlé aux gestionnaires de requêtes.

## 2. Architecture et outils

| Préoccupation | Choix | Pourquoi |
|---|---|---|
| Framework | FastAPI + Pydantic v2 | Validation et document OpenAPI gratuits ; ce document pilote ensuite l'analyse DAST. |
| Métriques | `prometheus-fastapi-instrumentator` → Prometheus | Noms d'histogrammes et de compteurs standards, sans middleware maison. |
| Journaux | `logging` standard + formateur JSON | Un objet JSON par ligne sur stdout, ce qu'attendent les conteneurs et Kubernetes. |
| Traces | SDK OpenTelemetry → OTLP/HTTP → Jaeger | Neutre : remplacer Jaeger par Tempo est un changement de variable d'environnement. |
| Conteneur | Dockerfile multi-étapes sur `python:3.11-slim` | Les outils de build n'atteignent jamais la couche d'exécution. |
| Orchestration | Kubernetes via kind, avec Kustomize | Reproductible en local comme dans la CI. |
| CI/CD | GitHub Actions | Cinq jobs, décrits en §5. |

L'état est conservé dans deux dictionnaires en mémoire. C'est un arbitrage
assumé : un client de base de données, des migrations et la gestion des
connexions auraient consommé tout le budget de lignes sans rien démontrer de
ce que demande le sujet. La conséquence est énoncée honnêtement en §7.

## 3. Observabilité

**Métriques.** `/metrics` expose `http_requests_total`,
`http_request_duration_seconds_bucket` (qui alimente les panneaux p95) et
des compteurs de taille, étiquetés par `handler`, `method` et `status`. Les
chemins gardent leur forme de gabarit — `/calls/{call_id}`, jamais
`/calls/8f3a-…` — pour que les identifiants d'appel ne deviennent pas des
valeurs d'étiquette. Ce détail compte : sans lui, chaque nouvel appel
créerait une série temporelle et la cardinalité croîtrait sans limite.

**Journaux.** Chaque ligne est un objet JSON unique contenant horodatage,
niveau, logger, service, version, message, plus les champs structurés passés
par l'appelant. Le formateur récupère `trace_id` et `span_id` du span actif,
si bien qu'une trace ouverte dans Jaeger et les lignes de journal qu'elle a
produites se joignent sur `trace_id`. Les gestionnaires propres à Uvicorn
sont retirés au démarrage pour que les journaux d'accès soient eux aussi en
JSON, et non dans un second format différent.

**Traces.** FastAPI est instrumenté automatiquement : un span serveur par
requête, avec propagation W3C `traceparent`. S'y ajoute un span manuel
`regulation.affectation` portant `appel.priorite` et `regulation.affectee` —
une trace montre ainsi non seulement que la régulation s'est exécutée, mais
pourquoi elle a affecté un véhicule ou mis l'appel en attente. L'exportateur
se choisit avec la variable standard `OTEL_TRACES_EXPORTER`.

Un tableau de bord Grafana de sept panneaux (débit et p95 par endpoint,
répartition des codes de statut, taux d'erreur, totaux) est provisionné
depuis les sources dans `observability/` : il existe en tant que code, pas
en tant que clics dans une interface.

## 4. Sécurité

Cinq scanners, sur quatre couches différentes :

| Couche | Outil | Résultat |
|---|---|---|
| Code source Python | Bandit | Propre (code de sortie 0) |
| Motifs / OWASP | Semgrep `p/python`, `p/security-audit` | Exécuté en CI, SARIF vers l'onglet Security |
| Dépendances | pip-audit | Aucune vulnérabilité connue |
| Image conteneur | Trivy (HIGH/CRITICAL) | Exécuté à chaque build |
| API en fonctionnement | OWASP ZAP `zap-api-scan` | Exécuté contre le conteneur vivant |

L'analyse DAST est pilotée par le propre `/openapi.json` du service plutôt
que par un robot d'exploration : chaque endpoint documenté est sondé, y
compris les corps POST qu'un robot ne saurait pas construire. Le réglage des
règles est dans `.zap/rules.tsv`, et chacune des quatre exclusions porte une
raison écrite ; aucune règle n'est désactivée en bloc.

Durcissement du déploiement : utilisateur sans privilèges (uid 1001),
système de fichiers racine en lecture seule, toutes les capacités Linux
abandonnées, `allowPrivilegeEscalation: false`,
`seccompProfile: RuntimeDefault`, versions de dépendances figées et aucun
secret dans le dépôt. La publication d'image utilise le `GITHUB_TOKEN`
intégré vers GHCR : aucun identifiant de registre de longue durée n'a donc à
être stocké.

## 5. Chaîne CI/CD

```
lint-and-test ─┐
               ├─> build (Trivy + test de fumée) ─┬─> dast (ZAP)
sast ──────────┘                                  └─> deploy (kind + vérif)
```

1. **lint-and-test** — Ruff (style et formatage), pytest avec couverture.
2. **sast** — Bandit, Semgrep, pip-audit ; SARIF vers l'onglet Security.
3. **build** — construction multi-étapes, analyse Trivy, puis un test de
   fumée qui démarre réellement le conteneur et vérifie que `/health` et
   `/metrics` répondent. L'image n'est poussée vers GHCR que sur `main`.
4. **dast** — démarre le conteneur, injecte un véhicule et un appel pour que
   les réponses ne soient pas vides, puis lance l'analyse ZAP.
5. **deploy** — crée un cluster kind, charge l'image, applique `k8s/`, attend
   le déploiement et vérifie le service via un port-forward. En cas d'échec,
   l'état des pods et leurs journaux sont affichés : un build rouge
   s'explique de lui-même.

## 6. Déploiement Kubernetes

`k8s/` contient un namespace, une ConfigMap, un Deployment, un Service, un
HPA et un `kustomization.yaml`. Le Deployment tourne en 2 répliques avec une
mise à jour progressive sans interruption (`maxUnavailable: 0`), des requests
et limits CPU/mémoire, et deux sondes distinctes : la vivacité sur `/health`
redémarre un pod bloqué, tandis que la disponibilité sur `/ready` se contente
de le retirer du Service — un pod lent cesse de recevoir du trafic sans être
tué. Comme la racine est en lecture seule, un `emptyDir` est monté sur `/tmp`
pour l'espace de travail de Python.

## 7. Limites

- **État en mémoire.** Propre à chaque réplique et perdu au redémarrage. Avec
  2 répliques, deux requêtes successives peuvent atteindre des pods
  différents et voir des parcs différents. La correction honnête est Redis ou
  Postgres derrière la même interface.
- **Aucune authentification.** Tous les endpoints sont publics.
- **Le HPA exige metrics-server**, que kind n'installe pas par défaut.

## 8. Enseignements

Les bogues les plus utiles ont été ceux que l'outillage a trouvés, pas ceux
que j'avais anticipés. Quatre méritent d'être cités.

D'abord, trois tests échouaient sur un `KeyError: 'id'` déroutant qui
ressemblait à un endpoint cassé. Il n'en était rien :
`patient: str = Field(min_length=2)` faisait exactement son travail et
renvoyait `422` pour les noms d'un seul caractère de mes données de test.
Le test avait tort, l'application avait raison — bon argument pour vérifier
le code de statut avant d'aller chercher une clé dans le corps de réponse.

Ensuite, le processeur de spans OpenTelemetry tourne sur un fil d'arrière-plan
et, sous pytest, tentait d'écrire sur une sortie standard déjà fermée par le
lanceur de tests, produisant un mur d'erreurs après chaque exécution verte.
Plutôt que de le faire taire, j'ai fait respecter à `configure_tracing()` la
variable standard `OTEL_TRACES_EXPORTER`, positionnée à `none` dans
`conftest.py`. Le contournement est devenu une fonctionnalité : le même
commutateur choisit l'exportateur console pour un `uvicorn` nu et OTLP sous
Compose.

Troisièmement, `readOnlyRootFilesystem: true` n'est pas gratuit : Python a
besoin d'écrire quelque part, et le conteneur refuse de démarrer sans `/tmp`
inscriptible. La leçon générale est que chaque réglage de durcissement a un
coût ailleurs, et que la seule façon de le trouver est d'exécuter réellement
le système.

Quatrièmement, et c'est celui que j'aurais livré sans le voir : le panneau
p95 de Grafana annonçait **95 ms pour chaque endpoint**. La requête était
correcte ; les données ne l'étaient pas. `prometheus-fastapi-instrumentator`
fixe par défaut les tranches de latence par endpoint à `(0.1, 0.5, 1)` :
sur un service qui répond en ~4 ms, toutes les requêtes tombent dans la
première tranche et `histogram_quantile` se contente d'interpoler jusqu'à
~95 ms. Diviser `_sum` par `_count` a donné la vraie moyenne, 4,2 ms, et
révélé le mensonge. Après avoir fixé des tranches couvrant 2,5 ms à 5 s, le
p95 affiche 4,8 ms. La leçon : une métrique peut être présente, collectée et
tracée, et rester fausse ; un panneau de tableau de bord mérite d'être
recoupé avec une valeur obtenue autrement.

Changer ces bornes m'a aussi appris quelque chose sur Prometheus : la
disposition des tranches fait partie de l'identité de la série. Pendant une
fenêtre de calcul après le changement, ancien et nouveau schémas se mélangent
et le quantile est inexploitable. Cela se corrige seul quand les anciennes
séries sortent de la fenêtre.

Plus largement, le budget de lignes a été une contrainte de conception, pas
une gêne. Il a forcé la couche d'état à rester un dictionnaire et poussé
l'observabilité dans son propre module — ce qui se trouve être la bonne
séparation de toute façon.
