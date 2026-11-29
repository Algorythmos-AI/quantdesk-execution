# syntax=docker/dockerfile:1
# quantdesk-execution: the order gateway. Built by CI only (Docker is not run on the Mac). quantdesk-core is a
# private repository: CI checks it out at the commit in core.pin into ./_core (CORE_READ_TOKEN) before the build, so
# no credential enters the image or its build context beyond the checked-out source.

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
WORKDIR /src
COPY requirements-build.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements-build.txt
COPY _core ./_core
RUN pip wheel --no-cache-dir --no-deps --no-build-isolation -w /wheels ./_core
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY contracts ./contracts
RUN pip wheel --no-cache-dir --no-deps --no-build-isolation -w /wheels .

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC
COPY requirements.txt /tmp/requirements.txt
COPY --from=build /wheels /tmp/wheels
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
 && pip install --no-cache-dir --no-deps /tmp/wheels/*.whl \
 && rm -rf /tmp/wheels /tmp/requirements.txt \
 && pip uninstall -y pip \
 && useradd --system --uid 10020 --no-create-home --shell /usr/sbin/nologin qd
USER 10020:10020
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-I", "-m", "quantdesk_execution", "health"]
ENTRYPOINT ["python", "-I", "-m", "quantdesk_execution"]
CMD ["serve"]
