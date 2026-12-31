# Preuves — livrables 5 et 6

Pièces justificatives demandées par le sujet : preuves d'observabilité
(endpoint de métriques, tableau de bord, journaux, tracing) et résultats des
scans de sécurité (SAST + DAST).

Toutes les pièces proviennent d'exécutions réelles : la pile Compose locale
pour l'observabilité, la chaîne GitHub Actions pour les scans. Les données
sont synthétiques, générées par `scripts/demo.py` ; aucune donnée personnelle
réelle n'apparaît.

## Livrable 5 — observabilité

| Fichier | Ce qu'il montre |
|---|---|
| `01-metriques.txt` | Sortie brute de `GET /metrics` au format Prometheus. Les chemins gardent leur gabarit (`/calls/{call_id}`), ce qui borne la cardinalité. |
| `02-journaux.json` | Journaux structurés : un objet JSON par ligne, avec `trace_id` et `span_id` pour joindre une ligne à sa trace. |
| `03-trace-jaeger.json` | Une trace complète exportée depuis l'API Jaeger, avec le span métier `regulation.affectation` et ses attributs. |
| `09-grafana-dashboard.png` | Tableau de bord Grafana après 760 requêtes : débit et latence p95 par endpoint, répartition des codes de statut. |
| `10-jaeger-trace.png` | La même trace dans l'interface Jaeger : 5 spans, 2,21 ms, le span métier imbriqué sous `POST /calls`. |
| `11-prometheus-cibles.png` | Prometheus collecte bien la cible `ambulance-dispatch` (état `UP`). |

Le p95 affiché, **2,4 ms**, est la valeur corrigée. Avant d'ajuster les
tranches de l'histogramme, le même panneau annonçait ~95 ms pour tous les
endpoints : voir la section 8 du `RAPPORT.md`.

## Livrable 6 — sécurité

| Fichier | Outil | Résultat |
|---|---|---|
| `04-sast-bandit.sarif` | Bandit | **0 vulnérabilité** sur `app/` |
| `05-sast-semgrep.sarif` | Semgrep (`p/python`, `p/security-audit`) | **0 résultat** |
| `06-dast-zap.md` | OWASP ZAP | rapport lisible, synthèse des alertes |
| `07-dast-zap.json` | OWASP ZAP | rapport détaillé exploitable |
| `08-couverture.xml` | pytest-cov | couverture des tests |

> Les SARIF ont été allégés du catalogue des règles non déclenchées, qui
> pesait 688 Ko sans rien apporter. Les résultats sont intacts.

### Analyse de l'alerte ZAP « Path Traversal »

Le rapport DAST signale **1 alerte High**, sur `POST /ambulances`. Après
vérification, c'est un **faux positif** :

- le niveau de confiance annoncé par ZAP est **Low** (`High (Low)`) ;
- aucune chaîne de preuve n'accompagne l'alerte (`evidence` vide) ;
- l'application ne fait **aucun accès au système de fichiers** et **aucune
  exécution dynamique** : ni `open()`, ni `pathlib`, ni `subprocess`, ni
  `eval`. L'état tient dans deux dictionnaires en mémoire ;
- la charge envoyée était `callsign="ambulances"`. L'API renvoie la ressource
  créée, donc la valeur est réfléchie dans la réponse 201, et l'heuristique de
  ZAP interprète cette réflexion comme une traversée de répertoire.

L'alerte est conservée telle quelle dans le rapport plutôt que masquée : un
faux positif analysé et documenté vaut mieux qu'une règle désactivée en
silence. Les exclusions réellement appliquées sont dans `.zap/rules.tsv`, et
chacune porte sa raison.

## Reproduire ces preuves

```bash
docker compose up -d --build
python scripts/demo.py --url http://localhost:8010 --traffic 300
```

| Interface | Adresse |
|---|---|
| API | <http://localhost:8010/docs> |
| Grafana | <http://localhost:3010> |
| Prometheus | <http://localhost:9090> |
| Jaeger | <http://localhost:16686> |

Les pièces de sécurité se retéléchargent depuis n'importe quelle exécution de
la chaîne CI : onglet **Actions**, artefacts `rapports-sast` et
`rapport-dast-zap`.
