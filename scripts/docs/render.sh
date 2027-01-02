#!/bin/sh

#
# Copyright 2026-2027 Scott Gigawatt
#
# SPDX-License-Identifier: Apache-2.0
#
# render.sh: Start Zensical inside the Privateerr docs container.
#
# Usage: sh scripts/docs/render.sh build|serve [options]
#

set -eu

#
# Seed the temporary font cache so social cards render without a network.
#
font_cache=.cache/plugin/social/fonts/Roboto
mkdir -p "${font_cache}"
cp /usr/share/fonts/roboto/Roboto-*.ttf "${font_cache}/"

exec zensical "$@"
