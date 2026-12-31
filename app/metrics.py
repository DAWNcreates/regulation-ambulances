"""Métriques métier : état du parc et file d'attente, lus à chaque collecte."""

from collections import Counter
from collections.abc import Iterator

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from app.models import Ambulance, Call, Priority, UnitStatus


class RegulationCollector(Collector):
    """Calcule les valeurs depuis l'état du service au moment de la collecte :
    elles ne peuvent donc pas diverger de la réalité."""

    def __init__(self, fleet: dict[str, Ambulance], calls: dict[str, Call]) -> None:
        self._fleet = fleet
        self._calls = calls

    def collect(self) -> Iterator[GaugeMetricFamily]:
        # list() fige une copie : une requête peut modifier l'état en parallèle.
        parc = Counter(a.status for a in list(self._fleet.values()))
        file = Counter(
            c.priority
            for c in list(self._calls.values())
            if c.ambulance_id is None and not c.completed
        )

        ambulances = GaugeMetricFamily(
            "regulation_ambulances", "Ambulances par statut", labels=["statut"]
        )
        for statut in UnitStatus:
            ambulances.add_metric([statut.value], parc[statut])
        yield ambulances

        attente = GaugeMetricFamily(
            "regulation_appels_en_attente", "Appels sans ambulance", labels=["priorite"]
        )
        for priorite in Priority:
            attente.add_metric([priorite.value], file[priorite])
        yield attente
