# syntax=docker/dockerfile:1
#
# email-archive -- keeps emails from several addresses as ordinary files, and
# shows them like an inbox.
#
# Python's own image, one small program that reads the words in PDFs, and the
# folder archive/. It holds nothing of anyone's.
#
# Three stages: the base, the tests, the thing that runs. The runtime stage
# copies a file the test stage makes only when every test passes, so an image
# whose tests fail cannot exist.

# ------------------------------------------------------------------- base ---
FROM python:3.14.11-alpine3.25 AS base
RUN apk add --no-cache poppler-utils

# ------------------------------------------------------------------- test ---
FROM base AS test

COPY . /src
# As the user it will run as: root would ignore the permissions some tests put
# on their made-up folders.
RUN adduser -D -u 1031 -G users tester && chown -R tester /src
USER tester
WORKDIR /src
RUN python3 tests/run.py && touch /tmp/tests-passed

# ---------------------------------------------------------------- runtime ---
FROM base AS runtime

ARG IMAGE_SOURCE=""
LABEL org.opencontainers.image.title="email-archive" \
      org.opencontainers.image.source="${IMAGE_SOURCE}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.description="Personal project, not maintained. AI-written, unreviewed, unsupported: do not rely on it. Keeps emails exported from Google and Apple as ordinary files, and shows them like an inbox."

# 1031:100 is a user of the NAS it was made for, so that what it writes belongs
# to somebody there. The place for the index is made here with that owner,
# because Docker gives a new volume the owner of the folder it covers.
RUN adduser -D -H -u 1031 -G users -s /sbin/nologin archive \
 && mkdir /exports /mail /index && chown 1031:100 /index

COPY archive/ /app/archive/
RUN python3 -m compileall -q /app/archive
# Nothing reads this file. Copying it is what makes this stage wait for the
# tests: without it the build would skip them.
COPY --from=test /tmp/tests-passed /app/.tests-passed

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
USER 1031:100
EXPOSE 6245

# Deliberately NO `VOLUME` line: Docker would invent a nameless volume when no
# folder is given, and the emails would vanish with the next update.

# Unhealthy when one of its folders cannot be read or written as it should.
HEALTHCHECK --interval=300s --timeout=30s --start-period=30s --retries=2 \
  CMD wget -q -O /dev/null http://127.0.0.1:6245/healthz || exit 1

ENTRYPOINT ["python3", "-m", "archive.server"]
CMD []
