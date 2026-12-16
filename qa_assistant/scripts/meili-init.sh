#!/bin/sh
set -eu

: "${MEILI_URL:?MEILI_URL is required}"
: "${MEILI_KEY:?MEILI_KEY is required}"
: "${MEILI_INDEX:?MEILI_INDEX is required}"
: "${EMBED_DIM:?EMBED_DIM is required}"

if ! curl --fail --silent --show-error \
  -H "Authorization: Bearer ${MEILI_KEY}" \
  "${MEILI_URL}/health" >/dev/null; then
  echo "Meilisearch health check failed" >&2
  exit 1
fi

curl --fail --silent --show-error \
  -X POST "${MEILI_URL}/indexes" \
  -H "Authorization: Bearer ${MEILI_KEY}" \
  -H "Content-Type: application/json" \
  --data "{\"uid\":\"${MEILI_INDEX}\",\"primaryKey\":\"id\"}" >/dev/null 2>&1 || true

curl --fail --silent --show-error \
  -X PATCH "${MEILI_URL}/indexes/${MEILI_INDEX}/settings/embedders" \
  -H "Authorization: Bearer ${MEILI_KEY}" \
  -H "Content-Type: application/json" \
  --data "{\"local-embeddings\":{\"source\":\"userProvided\",\"dimensions\":${EMBED_DIM}}}" >/dev/null
