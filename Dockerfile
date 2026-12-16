# Reproducible CPU runner for RT Lab donor jobs (Linux, macOS, Windows Docker).
# Zero Google Colab subscription required; outputs verified <job>-<hash>.tgz to /out.
#
# Build:
#   docker build -t rtlab-runner .
# Run (auto-picks an open/needed job and writes the .tgz to ./out):
#   docker run --rm -v "$PWD/out:/out" rtlab-runner
# Run a specific job (optional NP=<ranks> controls MPI ranks):
#   docker run --rm -e NP=4 -v "$PWD/out:/out" rtlab-runner li2bh6-0gpa-q2

FROM python:3.12-slim

ENV RTLAB_MM=/opt/rtlab-mm \
    RTLAB_LOCAL=1 \
    RTLAB_OUT=/out \
    RTLAB_HOME=/tmp/rtlab-donor \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy run.py first so the Quantum ESPRESSO 7.4 conda-forge layer stays cached across repo updates.
COPY run.py /app/run.py
RUN python3 -c "import run; run.install()" \
    && rm -rf /opt/rtlab-mm/root/pkgs \
    && chmod -R a+rX /opt/rtlab-mm

COPY donate.py judge.py intake.py run_property.py board.json times.json tracks.json /app/
COPY donate/ /app/donate/
COPY jobs/ /app/jobs/
COPY notebooks/ /app/notebooks/

RUN mkdir -p /out && chmod 1777 /out

VOLUME ["/out"]

ENTRYPOINT ["python3", "/app/donate.py"]
CMD ["auto"]
