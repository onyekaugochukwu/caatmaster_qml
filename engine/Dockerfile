# The CaatMaster engine as a container: `docker run ... caatmaster run ...`
# for Kestra, Airflow (KubernetesPodOperator / DockerOperator), Dagster or a
# plain cron job. Mount the workflow, the input files and an output folder.
#
#   docker build -t caatmaster engine
#   docker run --rm -v "$PWD/work:/work" caatmaster run flow.caatflow \
#       --input Payments=payments.csv --out out
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLBACKEND=Agg \
    CAATMASTER_HOME=/home/caatmaster/.caatmaster

ARG BUILD_COMMIT=""
COPY . /tmp/engine
RUN if [ -n "$BUILD_COMMIT" ]; then printf 'COMMIT = "%s"\n' "$BUILD_COMMIT" > /tmp/engine/src/caatmaster/_build.py; fi \
 && pip install --no-cache-dir "/tmp/engine[ai]" \
 && rm -rf /tmp/engine \
 && useradd --create-home --uid 1000 caatmaster \
 && mkdir -p /work && chown caatmaster /work

USER caatmaster
WORKDIR /work
ENTRYPOINT ["caatmaster"]
CMD ["--help"]
