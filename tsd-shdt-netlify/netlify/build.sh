#!/usr/bin/env bash
# Netlify build entry. If VITE_API_BASE is set in Netlify's environment variables -> LIVE mode (dashboard talks to your hosted backend).
# Otherwise -> STATIC results viewer.
set -e; cd "$(dirname "$0")/.."
if [ -n "$VITE_API_BASE" ]; then
  echo "LIVE mode -> $VITE_API_BASE"
  (cd frontend && npm install --no-audit --no-fund && npm run build)
  rm -rf netlify/public && mkdir -p netlify/public && cp -r frontend/dist/. netlify/public/
  echo '/*  /index.html  200' > netlify/public/_redirects
else
  bash netlify/build_static.sh
fi
