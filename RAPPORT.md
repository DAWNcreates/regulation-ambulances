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

**Métriques.** `/metrics` expose le compteur de requêtes, l'histogramme de
latence et les tailles, étiquetés par `handler`, `method` et `status`. Les
chemins gardent leur gabarit — `/calls/{call_id}`, jamais `/calls/8f3a…` —
sinon chaque identifiant créerait une série temporelle et la cardinalité
croîtrait sans limite.

**Journaux.** Un objet JSON par ligne sur stdout. Le formateur y injecte
`trace_id` et `span_id` du span actif : une trace ouverte dans Jaeger et les
lignes qu'elle a produites se joignent sur `trace_id`. Les gestionnaires
d'Uvicorn sont remplacés au démarrage pour que les journaux d'accès soient
dans le même format.

**Traces.** FastAPI est instrumenté automatiquement (un span serveur par
requête, propagation W3C), avec en plus un span manuel `regulation.affectation`
portant `appel.priorite` et `regulation.affectee` : la trace montre non
seulement que la régulation a tourné, mais pourquoi elle a affecté ou mis en
attente. L'exportateur se choisit via `OTEL_TRACES_EXPORTER`.

Un tableau de bord Grafana de sept panneaux est provisionné depuis les sources
du dépôt : il existe en tant que code, pas en tant que clics.

## 4. Sécurité

| Couche | Outil | Résultat |
|---|---|---|
| Code source | Bandit | Propre |
| Motifs / OWASP | Semgrep | Exécuté en CI, SARIF vers l'onglet Security |
| Dépendances | pip-audit | Aucune vulnérabilité connue |
| Image | Trivy (HIGH/CRITICAL) | Bloquant depuis la PR #18 |
| API en marche | OWASP ZAP | Exécuté contre le conteneur vivant |

L'analyse DAST part du `/openapi.json` du service plutôt que d'un robot
d'exploration : tous les endpoints documentés sont sondés, y compris les corps
POST qu'un robot ne saurait pas construire. Chacune des exclusions de
`.zap/rules.tsv` porte sa raison écrite.

Durcissement : utilisateur sans privilèges (uid 1001), racine en lecture seule,
capacités Linux abandonnées, `allowPrivilegeEscalation: false`, dépendances
figées, aucun secret dans le dépôt. La publication utilise le `GITHUB_TOKEN`
intégré, donc aucun identifiant de registre n'est stocké.

## 5. Chaîne CI/CD

```
lint-and-test ─┐
               ├─> build (Trivy + test de fumée) ─┬─> dast (ZAP)
sast ──────────┘                                  └─> deploy (kind + vérif)
```

Cinq jobs, détaillés dans le README. Deux choix méritent d'être signalés. Le
job `build` ne se contente pas de construire l'image : il la démarre et vérifie
que `/health` et `/metrics` répondent, car une image qui compile n'est pas une
image qui fonctionne. Et l'image n'est poussée vers GHCR que depuis `main` :
les constructions de pull request sont vérifiées mais jamais publiées.

En cas d'échec du déploiement, le job affiche l'état des pods et leurs
journaux, pour qu'une CI rouge s'explique d'elle-même.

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

Les bogues les plus utiles ont été ceux que l'outillage a trouvés, pas ceux que
j'avais anticipés.

**Un test faux accuse le code.** Trois tests échouaient sur un `KeyError: 'id'`
qui ressemblait à un endpoint cassé. En réalité `Field(min_length=2)` faisait
son travail et renvoyait `422` pour des noms d'un seul caractère dans mes
données de test. Vérifier le code de statut avant de lire le corps de la
réponse aurait montré le problème tout de suite.

**Un contournement peut devenir une fonctionnalité.** Le processeur de spans
OpenTelemetry écrivait, depuis un fil d'arrière-plan, sur une sortie que pytest
avait déjà fermée. Plutôt que de le faire taire, j'ai fait respecter la
variable standard `OTEL_TRACES_EXPORTER`. Le même commutateur choisit
maintenant la console pour un `uvicorn` nu, OTLP sous Compose et rien du tout
en test.

**Une métrique peut être fausse tout en étant présente.** Le panneau p95
annonçait 95 ms pour chaque endpoint. La requête était correcte, les données
non : les tranches par défaut (`0.1, 0.5, 1`) sont trop grossières pour un
service qui répond en 4 ms, donc tout tombait dans la première et le quantile
interpolait. `_sum / _count` a donné la vraie moyenne et révélé l'erreur ;
après correction des tranches, le p95 affiche 4,8 ms. Un panneau mérite d'être
recoupé avec une valeur obtenue autrement.

**Le durcissement a un coût ailleurs.** `readOnlyRootFilesystem: true` empêche
le conteneur de démarrer tant que `/tmp` n'est pas monté en `emptyDir`. De
même, rendre les scans bloquants a immédiatement arrêté la chaîne sur quatre
CVE HIGH présentes dans l'image depuis le début : le scan ne les avait pas
créées, il les avait seulement signalées sans bloquer.

Enfin, la revue par les pairs a trouvé ce que la CI ne pouvait pas voir : deux
pull requests correctes séparément se sont fusionnées sans conflit, en
réintroduisant une condition de course qu'aucun test ne couvrait.

L'échange a compté quatre relectures croisées. Marwa a relu les PR #2, #4 et
#12 ; ses remarques sur la concurrence et sur les scans non bloquants ont
donné les PR #17 et #18. Sahar a relu la PR #22, en relevant un risque de
double enregistrement du collecteur au rechargement du module, une lecture de
l'état hors du verrou introduit par la PR #17, et un seuil d'alerte d'une
minute discutable pour un appel critique.

Plus largement, le budget de 150 lignes a été une contrainte de conception
utile : il a maintenu la couche d'état dans un dictionnaire et poussé
l'observabilité dans son propre module.
