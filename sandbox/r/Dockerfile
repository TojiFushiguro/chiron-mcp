# The R box for Ask's code tool. Build from the sandbox folder:
#   docker build -f sandbox/r/Dockerfile -t ask-sandbox-r:1 sandbox
# A box has no network when it runs, so every package code may load is installed here
# (Debian's own builds of the CRAN packages, fixed by the Debian release). plotly and
# htmlwidgets make interactive charts, saved as one self-contained HTML file.
# Base images by digest (the list for every platform, so a Mac and a server build the same):
# a rebuild uses exactly these until they are raised on purpose, like the pins in
# constraints.txt. Raised 19 Dec 2026.
FROM debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c

# Debian's security updates published since the base image was made, then the packages.
RUN apt-get update \
 && apt-get -y upgrade \
 && apt-get install -y --no-install-recommends \
      r-base-core r-cran-survival r-cran-ggplot2 r-cran-dplyr r-cran-tidyr r-cran-broom \
      r-cran-readr r-cran-jsonlite r-cran-plotly r-cran-htmlwidgets fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
# Debian's r-cran-plotly swaps plotly's own plotly.js (2.x) for Debian's 1.31.2 from 2017, which
# R plotly 4.10 cannot drive: every chart came out blank ("must provide button 'name'"). CRAN's
# plotly, pinned, brings the plotly.js it is made for; Debian's package stays for its dependencies.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/* \
 && Rscript -e "download.file('https://cloud.r-project.org/src/contrib/Archive/plotly/plotly_4.10.4.tar.gz', '/tmp/plotly.tar.gz'); install.packages('/tmp/plotly.tar.gz', repos = NULL, type = 'source', lib = '/usr/local/lib/R/site-library')" \
 && rm -f /tmp/plotly.tar.gz \
 && Rscript -e "stopifnot(packageVersion('plotly') == '4.10.4')" \
 && (dpkg-query -W -f '${Package} ${Version}\n' 'r-*' > /opt/packages.txt; echo 'plotly (CRAN) 4.10.4' >> /opt/packages.txt) \
 && (find / -xdev -perm /6000 -type f -exec chmod a-s {} + 2>/dev/null || true)

COPY run.sh /opt/ask/run.sh
RUN chmod 0755 /opt/ask/run.sh && mkdir -p /work && chmod 1777 /work

ENV HOME=/tmp R_LIBS_USER=/nonexistent OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER 65534:65534
WORKDIR /work
ENTRYPOINT ["/opt/ask/run.sh"]
