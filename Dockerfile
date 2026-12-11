# One small image for both the pet and the operator. Only the Python
# standard library is used, so nothing is installed from a package index.
ARG BASE=ubuntu:24.04
FROM ${BASE}
RUN command -v python3 >/dev/null || (apt-get update \
 && apt-get install -y --no-install-recommends python3-minimal \
 && rm -rf /var/lib/apt/lists/*)
WORKDIR /app
COPY podpets /app/podpets
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 65534
EXPOSE 8080
CMD ["python3", "-m", "podpets.pet"]
