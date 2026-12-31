# syntax=docker/dockerfile:1

# ---- étape de construction : dépendances dans un virtualenv autonome -----
FROM python:3.11-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY requirements.txt .
# setuptools et wheel ne servent qu'à l'installation : les retirer évite
# d'embarquer leurs vulnérabilités dans l'image finale.
RUN pip install -r requirements.txt \
 && pip uninstall -y setuptools wheel

# ---- étape d'exécution : seulement le venv et l'application --------------
FROM python:3.11-slim AS runtime

# L'image de base fournit aussi ces outils, inutiles à l'exécution.
RUN pip uninstall -y setuptools wheel

# Utilisateur sans privilèges : rien dans le service n'exige root, et une
# exécution en root serait rejetée par les règles de sécurité du cluster.
RUN groupadd --system --gid 1001 app \
 && useradd --system --uid 1001 --gid app --no-create-home app

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OTEL_SERVICE_NAME=ambulance-dispatch

COPY --from=builder /opt/venv /opt/venv

WORKDIR /srv
COPY --chown=app:app app ./app

USER app
EXPOSE 8000

# Utilise la bibliothèque standard plutôt que d'ajouter curl à l'image.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u,sys; sys.exit(0 if u.urlopen('http://127.0.0.1:8000/health',timeout=2).status==200 else 1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
