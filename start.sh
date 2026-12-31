#!/bin/sh
# Charon Rocky を起動する。初回は README の「準備」を先に行う。
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -m rocky "$@"
