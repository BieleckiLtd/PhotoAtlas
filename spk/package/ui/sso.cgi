#!/bin/sh
# DSM sign-in (see photoatlas/dsm_sso.py). DSM runs this as the package user, with the
# visitor's DSM cookie and X-SYNO-TOKEN in the environment.
UI="$(cd "$(dirname "$0")" && pwd -P)"
PKG="$(basename "$(dirname "$UI")")"
TARGET="/var/packages/$PKG/target"
VAR="/var/packages/$PKG/var"
export PHOTOATLAS_DATA="$VAR"
export PHOTOATLAS_CONFIG="$VAR/photoatlas.toml"
export PYTHONPATH="$TARGET/app"
export PYTHONDONTWRITEBYTECODE=1
export HOME="$VAR"
exec "$TARGET/python/bin/python3" -m photoatlas.dsm_sso
