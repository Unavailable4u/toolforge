# The image tool sandboxes run in (docs/runtime-image.md). Build it with `toolforge images build`.
# It stays on this machine: it is tagged toolforge-runtime:py312 and never pushed.
FROM python:3.12-slim

LABEL org.opencontainers.image.title="toolforge-runtime" \
      org.opencontainers.image.description="Python 3.12 with a fixed set of pinned libraries for ToolForge tools"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Wheels only, no dependency resolution, exact versions, and every file checked against the hashes in requirements.txt: what is installed
# is exactly that list, and a file that differs from the one that was tested is refused. requirements.txt is generated from
# requirements.in (docs/DEPENDENCIES.md, "The lock"). The base image above is named by digest once `toolforge images pin` has been run.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary=:all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Sandboxes start containers from this image as an unprivileged user with a read-only root filesystem; nothing here needs to be
# writable at run time.
