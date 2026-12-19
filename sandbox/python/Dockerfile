# The Python box for Ask's code tool. Build from the sandbox folder:
#   docker build -f sandbox/python/Dockerfile -t ask-sandbox-python:1 sandbox
# A box has no network when it runs, so everything code may import is installed here, at
# pinned versions, and pip itself is removed afterwards.
# Base images by digest (the list for every platform, so a Mac and a server build the same):
# a rebuild uses exactly these until they are raised on purpose, like the pins in
# constraints.txt. Raised 19 Dec 2026.
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

# Debian's security updates published since the base image was made.
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN pip install \
      numpy==2.1.3 pandas==2.2.3 scipy==1.14.1 statsmodels==0.14.4 scikit-learn==1.5.2 \
      matplotlib==3.9.2 seaborn==0.13.2 plotly==5.24.1 pyarrow==23.0.1 openpyxl==3.1.5 \
      lifelines==0.30.0 \
 && pip freeze > /opt/packages.txt \
 && pip uninstall -y pip setuptools wheel \
 && (find / -xdev -perm /6000 -type f -exec chmod a-s {} + 2>/dev/null || true)

COPY run.sh /opt/ask/run.sh
RUN chmod 0755 /opt/ask/run.sh && mkdir -p /work && chmod 1777 /work

# No home, no caches outside /tmp; one thread per maths library (the box gets one CPU).
ENV HOME=/tmp MPLBACKEND=Agg MPLCONFIGDIR=/tmp/matplotlib \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
USER 65534:65534
WORKDIR /work
ENTRYPOINT ["/opt/ask/run.sh"]
