# The Python box for Ask's code tool. Build from the sandbox folder:
#   docker build -f sandbox/python/Dockerfile -t ask-sandbox-python:1 sandbox
# A box has no network when it runs, so everything code may import is installed here, at
# pinned versions, and pip itself is removed afterwards.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN pip install \
      numpy==2.1.3 pandas==2.2.3 scipy==1.14.1 statsmodels==0.14.4 scikit-learn==1.5.2 \
      matplotlib==3.9.2 seaborn==0.13.2 plotly==5.24.1 pyarrow==18.0.0 openpyxl==3.1.5 \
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
