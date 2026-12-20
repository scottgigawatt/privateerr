#!/bin/sh

#
# Copyright 2025-2026 Scott Gigawatt
#
# SPDX-License-Identifier: Apache-2.0
#
# check-compose-exception-policy.sh: Keep temporary Compose exceptions bound
#                                   to its reviewed artifact and exact scope.
#
# Usage: test/policy/check-compose-exception-policy.sh [repository-root]
#

#
# Resolve the checkout or an isolated fixture without depending on its name.
#
set -eu
repository_root=${1:-$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)}
cd "${repository_root}"
reviewed_tag='v5.8.1@sha256:37ba7d58d1177e10aa5a1bd0053aab6b8c4e09f20f24f5f27b5684bd430164cb'

#
# Require a new reachability review when the donor changes. Module versions
# alone cannot establish that a vulnerable package is absent from a new binary.
#
if ! grep -F -x 'FROM docker/compose-bin:v5.8.1@sha256:37ba7d58d1177e10aa5a1bd0053aab6b8c4e09f20f24f5f27b5684bd430164cb AS compose' 'test/Dockerfile' >/dev/null; then
    echo 'Compose donor changed; remove the exception or review its binary evidence again.' >&2
    exit 1
fi

#
# Require exactly the reviewed IDs and validate each entry independently.
#
awk -v expected_path='usr/local/lib/docker/cli-plugins/docker-compose' -v reviewed_tag="${reviewed_tag}" '
    BEGIN {
        count = split("CVE-2026-78661 CVE-2026-97044 CVE-2026-97047 CVE-2026-97048 CVE-2026-97049 CVE-2026-97050 CVE-2026-97053", expected, " ")
    }
    function complete_entry(    rationale) {
        rationale = entry == 1 ? "are absent" : "Affected code may be present."
        return state == 6 && index(statement, "Owner: scottgigawatt.") &&
            index(statement, reviewed_tag) && index(statement, rationale)
    }
    /^[[:space:]]*#/ || /^[[:space:]]*$/ { next }
    state == 0 && $0 == "vulnerabilities:" { state = 1; next }
    /^  - id: / {
        if ((entry == 0 && state != 1) || (entry > 0 && !complete_entry())) invalid = 1
        entry++
        if (entry > count || $0 != "  - id: " expected[entry]) invalid = 1
        statement = ""
        state = 2
        next
    }
    state == 2 && $0 == "    paths:" { state++; next }
    state == 3 && $0 == "      - " expected_path { state++; next }
    state == 4 && $0 == "    expired_at: 2027-01-04" { state++; next }
    state == 5 && $0 == "    statement: >-" { state++; next }
    state == 6 && /^      [^[:space:]]/ { statement = statement substr($0, 7) " "; next }
    { invalid = 1 }
    END {
        if (invalid || entry != count || !complete_entry()) {
            print "Compose exception scope changed; retain the reviewed IDs, path, owner, pin, and expiry." > "/dev/stderr"
            exit 1
        }
    }
' .trivyignore.yaml
printf '%s\n' 'Compose exception scope and reviewed donor match.'
