"""Observabilité : journaux JSON structurés, métriques Prometheus, traces OTel.

Ce module est séparé de ``app/main.py`` pour que le service lui-même reste
sous la limite de 150 lignes et que la partie observabilité puisse être
relue indépendamment.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace import format_span_id, format_trace_id
from prometheus_fastapi_instrumentator import Instrumentator, metrics

SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "ambulance-dispatch")
SERVICE_VERSION = os.getenv("SERVICE_VERSION", "1.0.0")
OTLP_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
TRACES_EXPORTER = os.getenv("OTEL_TRACES_EXPORTER", "").lower()
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Champs déjà présents sur tout LogRecord : tout le reste a été passé par
# l'appelant via `extra=` et a sa place dans la charge utile structurée.
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "asctime",
    "message",
    "taskName",
}


class JsonLogFormatter(logging.Formatter):
    """Rend chaque enregistrement en un objet JSON corrélé à la trace active."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "message": record.getMessage(),
        }

        # Corrèle la ligne de journal avec le span qui l'a produite : une trace
        # dans Jaeger et les journaux de la même requête se joignent sur
        # trace_id.
        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx.is_valid:
            payload["trace_id"] = format_trace_id(ctx.trace_id)
            payload["span_id"] = format_span_id(ctx.span_id)

        for key, value in record.__dict__.items():
            if key not in _RESERVED:
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging() -> None:
    """Écrit des journaux structurés sur stdout ; la collecte revient au
    moteur de conteneurs."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(LOG_LEVEL)

    # Uvicorn installe ses propres gestionnaires : on les retire pour que
    # toutes les lignes soient en JSON.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True


def configure_tracing() -> None:
    """Installe le fournisseur de traces global.

    Exporte en OTLP/HTTP quand OTEL_EXPORTER_OTLP_ENDPOINT est défini (Compose
    et Kubernetes le font) ; sinon les spans partent sur stdout, ce qui permet
    de lancer `uvicorn` seul sans collecteur.
    """
    resource = Resource.create({"service.name": SERVICE_NAME, "service.version": SERVICE_VERSION})
    provider = TracerProvider(resource=resource)

    # Respecte la variable standard OTEL_TRACES_EXPORTER. « none » construit
    # les spans sans les exporter, ce dont la suite de tests a besoin ; sinon
    # on prend OTLP si un collecteur est configuré, stdout à défaut.
    choice = TRACES_EXPORTER or ("otlp" if OTLP_ENDPOINT else "console")
    if choice != "none":
        exporter = OTLPSpanExporter() if choice == "otlp" else ConsoleSpanExporter()
        provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)


def instrument(app: FastAPI) -> None:
    """Branche journalisation, métriques et traces sur l'application."""
    configure_logging()
    configure_tracing()

    # Expose /metrics : compteur de requêtes, histogramme de latence et
    # tailles, étiquetés par méthode, gabarit de chemin et code de statut.
    instrumentator = Instrumentator(
        should_group_status_codes=False,
        excluded_handlers=["/metrics", "/health", "/ready"],
    )

    # Les tranches de latence par endpoint valent (0.1, 0.5, 1) par défaut.
    # Beaucoup trop grossier ici : toutes les requêtes tombent dans la
    # première tranche, donc histogram_quantile interpole et annonce ~95 ms
    # pour chaque endpoint quelle que soit la latence réelle. Ces tranches
    # couvrent l'ordre de grandeur réel du service (quelques millisecondes).
    instrumentator.add(
        metrics.default(
            latency_lowr_buckets=(
                0.0025,
                0.005,
                0.01,
                0.025,
                0.05,
                0.1,
                0.25,
                0.5,
                1,
                2.5,
                5,
            ),
        )
    )
    instrumentator.instrument(app).expose(app, endpoint="/metrics", include_in_schema=True)

    # Crée un span serveur par requête et propage les en-têtes W3C traceparent.
    FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics,health,ready")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)
