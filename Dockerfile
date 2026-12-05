# Reproducible image: pinned interpreter tag + fully pinned dependency closure.
FROM python:3.11.9-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.lock ./
RUN pip install --only-binary=:all: -r requirements.lock

COPY pyproject.toml ./
COPY src ./src
COPY tests ./tests
COPY data ./data
COPY web ./web

# Web app (optional): docker run --rm -p 8000:8000 yubi-bond-pricer python -m bondpricer serve --host 0.0.0.0
EXPOSE 8000

# 1) invariant/unit/adversarial test suite  2) sample + adversarial pricing  3) benchmark
CMD ["sh", "-c", "python -m pytest && python -m bondpricer demo --out /app/out"]