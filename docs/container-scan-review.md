# Container security review

Use this page to assess published image findings, unreleased fixes, retained security controls, and the conditions for removing the temporary Compose exception. Privateerr uses only the Python standard library; validation and documentation tools belong to the test-only Buccaneerr image.

## December 3, 2026 published image audit

Trivy 0.76.2 scanned the immutable runtime manifests of each published image for `linux/amd64`, `linux/arm64`, and `linux/arm/v7`. Each report matched the expected architecture and ARM variant. The comprehensive scan included every severity and unfixed finding with an empty ignore file. A separate precise scan applied the fixable HIGH/CRITICAL gate. Both used the December 3 database updated at 19:06 UTC.

| Published image | Index digest | Whole-image findings on each platform |
| --- | --- | --- |
| Privateerr 2.4.5 | `sha256:8ed7474a2211104552d4fe2a18f246270673da09b348e8c570df77faa76228b9` | 7 HIGH, 7 MEDIUM, 6 LOW |
| Privateerr edge | `sha256:dffd4becedcbe31ce89db135d53e2652d89df2e9fe6f6e99c97c488c048d58d6` | 7 HIGH, 4 MEDIUM, 6 LOW |
| Buccaneerr 2.4.5 | `sha256:4758820c18317af13f1cdfc36df1a662002b3e8bd3060264cd2bfdfc25645c89` | 8 HIGH, 11 MEDIUM, 6 LOW, 2 UNKNOWN |
| Buccaneerr edge | `sha256:b48e507078fc41cbb5e14657fddaf9821bbb4e711012d4894ff49bddd6a64e58` | 8 HIGH, 8 MEDIUM, 6 LOW, 2 UNKNOWN |

Stable images identify revision `1a10c5e75e91c17c3aa6947ed7ca821fadcfbe7b`. Edge images identify `f48f3a4951c0b847d3e106f532823fc7f0da10e5`. All twelve published manifests fail the fixable HIGH/CRITICAL gate on seven package findings. Three concern BusyBox 1.37.0-r31 and its shell and TLS helpers. Four concern OpenSSL libraries at 3.5.9-r1. Stable also retains three MEDIUM libexpat 2.10.0-r0 findings. The [bootstrap-wheel assessment](#python-bootstrap-wheel) covers additional vendored dependencies.

## Candidate image fixes

Both Dockerfiles require BusyBox 1.37.0-r32 and OpenSSL 3.5.10-r0 or later from signed Alpine 3.24 repositories. These requirements refresh the cached package installation layer. The candidate manifests also include libexpat 2.11.0-r0. A successful main publication delivers the fixes to `edge`. A stable release delivers them to `latest`.

Across all three platforms, the production candidate has zero whole-image findings. Each Buccaneerr candidate has one HIGH, four MEDIUM, and two UNKNOWN findings in its Go tools. All six candidates pass the fixable HIGH/CRITICAL gate. The only suppressed finding is CVE-2026-78661 in the reviewed Compose binary.

The December 3 Buccaneerr candidates used Docker CLI 29.10.1 from `docker:29.10.1-cli@sha256:4e60c31615e83523afbb59773b25d055c0da9edcd5f80a4c6a6eebad49de1a25` and the [official Compose 5.8.1 donor](https://github.com/docker/compose/releases/tag/v5.8.1). The [Buccaneerr Dockerfile](https://github.com/scottgigawatt/privateerr/blob/main/test/Dockerfile) defines the current CLI pin. Privateerr declares no scheduled jobs, which require Docker Engine 29.10 or later with the jobs extension enabled.

## Remaining Go-tool findings

Official Compose 5.8.1 still embeds `golang.org/x/net v0.60.0` and `golang.org/x/crypto v0.57.0`. Raw scans of every supported donor platform retain HIGH [CVE-2026-78661](https://pkg.go.dev/vuln/GO-2026-6860), MEDIUM [CVE-2026-97045](https://pkg.go.dev/vuln/GO-2026-6866), and UNKNOWN [GO-2026-5932](https://pkg.go.dev/vuln/GO-2026-5932). Module fixes exist upstream, but the current official donor has not adopted them. Preserve the official binary rather than rebuilding its dependency graph locally.

Compose also reports MEDIUM [CVE-2026-128085](https://github.com/open-telemetry/opentelemetry-go/security/advisories/GHSA-q7gw-24fr-5p69) for both `go.opentelemetry.io/otel/sdk` and `go.opentelemetry.io/otel/trace` at 1.46.0. The upstream fix is 1.47.0; the current official Compose donor has not adopted it. This finding remains visible without an exception.

Alpine’s signed [actionlint 1.7.12-r3 package](https://pkgs.alpinelinux.org/package/edge/community/x86_64/actionlint) uses Go 1.27.3 and retains CVE-2026-97054. The current package has not adopted the patched runtime. Actionlint's [Windows-specific CVE-2026-39824](https://pkg.go.dev/vuln/GO-2026-5024) remains visible without an exception. Module metadata does not establish that every affected package is included or invoked by supported commands.

## December 3, 2026 temporary Compose exception

The latest official Compose 5.8.1 binary embeds x/net 0.60.0. The [Go advisory](https://pkg.go.dev/vuln/GO-2026-6860) identifies four parser functions in `golang.org/x/net/html` and gives 0.62.0 as the first fixed version. The December 3 review found the affected package absent on every supported platform. Fresh extraction reproduced each donor checksum and symbol count below.

The [temporary exception](https://github.com/scottgigawatt/privateerr/blob/main/.trivyignore.yaml) documents the separate absence-based exclusion for `CVE-2026-78661` at `usr/local/lib/docker/cli-plugins/docker-compose`. Its owner is `scottgigawatt`. It expires on **January 4, 2027 at 00:00 UTC** and applies only to Buccaneerr scans, which display suppressed findings. Production scans use no exceptions. Raw audits use `--ignorefile /dev/null`.

On December 5, 2026, the [latest official Compose release](https://github.com/docker/compose/releases/tag/v5.8.1) was still 5.8.1. The published donor index and the three platform binaries matched the SHA-256 values below. Trivy 0.77.0 with the December 5 01:01 UTC database still reported CVE-2026-78661 in each Buccaneerr 2.5.0 and edge runtime manifest before applying the exception. All six production Privateerr manifests had zero whole-image findings. The matching binary hashes preserve the December 3 package and symbol evidence through this review.

On December 9, 2026, Docker’s latest stable Compose release remained [5.8.1](https://github.com/docker/compose/releases/tag/v5.8.1). The published donor index and all three freshly extracted binary checksums matched the reviewed values below. Go build metadata reported x/net 0.60.0 on each platform. Symbol inspection recovered x/net symbols on all three and found zero symbols in `golang.org/x/net/html` or its nested packages. The [Go module fix](https://pkg.go.dev/vuln/GO-2026-6860) remains available in x/net 0.62.0, and Docker has yet to publish a stable Compose donor with that version.

The December 9 Trivy 0.77.0 audit used the 13:20 UTC database and scanned each published Privateerr and Buccaneerr 2.5.2 and edge runtime manifest with all severities and no ignore file. Each Privateerr platform and channel had four HIGH, 20 MEDIUM, and four LOW entries. Each Buccaneerr platform and channel had five HIGH, 24 MEDIUM, four LOW, and 22 UNKNOWN entries. Four HIGH entries in each image share CVE-2026-115791 across Alpine’s Python 3.14.10-r1 packages. A fresh build updates those packages from Alpine 3.25; the [Python 3.14.11 changelog](https://docs.python.org/3.14/whatsnew/changelog.html#python-3-14-11-final) records the fix. Buccaneerr’s fifth HIGH entry is the Compose finding above.

### December 20, 2026 residual Compose risk

The [Buccaneerr validation scan](https://github.com/scottgigawatt/privateerr/actions/runs/50690533787/job/156416539716) reported eight HIGH findings across six unique advisories in the same Compose 5.8.1 binary: `CVE-2026-97044`, `CVE-2026-97047`, `CVE-2026-97048`, `CVE-2026-97049`, `CVE-2026-97050`, `CVE-2026-97053`. Two advisories appear under both the Go standard library and `golang.org/x/net`. Published stable 5.8.1 contains Go 1.27.4 and x/net 0.60.0 across amd64, arm64 and ARMv7. The reviewed official edge index `sha256:142dc6d38b9aed389ff8f9ad160e7c0f9acc2f087cb30cbfd3f7b7d115cb8129` contains Go 1.27.5 but still has x/net 0.60.0. Neither contains both fixes.

These six exceptions are temporary residual-risk acceptance, **not** evidence that affected code is absent. They apply only to the exact test-only Buccaneerr binary path `usr/local/lib/docker/cli-plugins/docker-compose`, under the same reviewed digest, and expire on **January 4, 2027 at 00:00 UTC**. Buccaneerr validates controlled fixtures and is not a production image. Do not use it as a general-purpose Compose client while these findings remain open. CI still displays suppressed findings. Production Privateerr scans still use no ignore file, and raw review scans use `--ignorefile /dev/null`.

Remove or reassess the exceptions before expiry or when the donor changes. Verify a candidate contains Go 1.27.5 and x/net 0.64.0 or their applicable fixes across all three architectures, and require a raw scan and successful Compose validation before retiring the exceptions. Do not extend solely to pass CI.

### Verify the reviewed binary

The reviewed donor is `docker/compose-bin:v5.8.1@sha256:37ba7d58d1177e10aa5a1bd0053aab6b8c4e09f20f24f5f27b5684bd430164cb`. Docker Buildx extracted each Linux platform into a disposable directory without executing its binary. Go build metadata confirmed the architecture and ARMv7 variant.

| Platform | Donor runtime manifest | Binary SHA-256 |
| --- | --- | --- |
| `linux/amd64` | `sha256:096fa87c888889881653c5afb2064c4247b4275cf815f28a539b274c696ca12b` | `cf2713394ca63900da5d00e0be12045634cea93a504e1ab2f2ae24eed7f2d359` |
| `linux/arm64` | `sha256:666af0d13847241ae602116d0c41eb9ef1fbda0243d0f7609cccfc88de2c382c` | `e169103deb35aa6633a78eca0a2a0658275d573dd689a33c839c71badfa00cce` |
| `linux/arm/v7` | `sha256:e058855c68add8d7d81be547e3ff2e5b89e38b6c53603c152bb8993e73e9a3f5` | `33e4ffe998e3aee4bedeac7d1a4546c8937ecf9d87aa377860efd1591c19245f` |

Go 1.27.4 and `govulncheck v1.9.0` inspected binaries built with Go 1.27.4. Both `go tool nm` and `govulncheck -mode=extract` recovered symbols and found no `golang.org/x/net/html` package or nested packages. Nonzero x/net counts provide a positive control:

| Platform | Recovered Go symbols | x/net symbols | HTML package symbols |
| --- | --- | --- | --- |
| `linux/amd64` | 36,709 | 383 | 0 |
| `linux/arm64` | 36,637 | 382 | 0 |
| `linux/arm/v7` | 36,634 | 383 | 0 |

To repeat this check, use Go 1.27.4, `govulncheck v1.9.0`, and `jq`. Extract and hash-check a binary from the manifests above and set `COMPOSE_BINARY` to its local path. These commands inspect it without execution:

```sh
go version -m "${COMPOSE_BINARY}"
go tool nm "${COMPOSE_BINARY}" > compose-symbols.txt
govulncheck -mode=extract "${COMPOSE_BINARY}" > compose-symbols.jsonl
govulncheck -mode=binary -scan=symbol -json "${COMPOSE_BINARY}" > compose-vulnerabilities.json
jq -s -e '.[1].pkgSymbols as $symbols | ($symbols | length > 0) and any($symbols[]; (.pkg // "") | startswith("golang.org/x/net/")) and all($symbols[]; (.pkg != "golang.org/x/net/html") and ((.pkg // "") | startswith("golang.org/x/net/html/") | not))' compose-symbols.jsonl
```

The final command must succeed. Keep module-level reports: a missing package trace does not declare Compose vulnerability-free or establish that unrelated findings are harmless.

### Remove or reassess the exception

The [scope guard](https://github.com/scottgigawatt/privateerr/blob/main/test/policy/check-compose-exception-policy.sh) and [rejection fixtures](https://github.com/scottgigawatt/privateerr/blob/main/test/helpers/test-compose-exception-policy.sh) reject a changed donor, additional path or advisory, second exception, or extended expiry. Trivy enforces the UTC expiry.

1. Before expiry, check for an official donor containing x/net 0.62.0 or later. Inspect its binary contents and run unfiltered scans on every supported platform.
2. Remove the exception when the upstream fix can be adopted. If the donor changes while the finding remains, repeat the package and symbol assessment; never carry the exception forward automatically or extend it solely to obtain a passing build.
3. When removing it, remove `.trivyignore.yaml`, its workflow settings and build path filter, the dedicated guard and fixture scripts, their workflow-helper calls, and the pre-commit hook. Update this page and the security policy together.
4. Run `make test-workflows`, repository hooks, and strict documentation checks. Confirm the image gate passes and review the unfiltered report before merging.

## Retained controls

| Control | Current reason to retain it |
| --- | --- |
| [KaTeX override](https://github.com/scottgigawatt/privateerr/blob/main/test/package.json) | The math extension still requires `^0.16.0`; removing the override restores the older range affected by [CVE-2026-103923](https://github.com/advisories/GHSA-238p-pmpm-9mq7). |
| Active virtualenv seed-wheel cleanup | Keep complete upstream wheels selected for Python 3.14, their integrity checks, and the unchanged upstream SBOM. Remove only inactive wheel archives. |
| Date compatibility shim | The unmodified PIA token script still calls `date --date='1 day'`; the wrapper translates that syntax for BusyBox. |
| Targeted Hadolint exceptions | DL3018 permits stable APK security refreshes. The two DL3064 comments cover non-secret Privateerr install-path names. |

Buccaneerr fetches only Alpine's signed actionlint APK from a command-specific edge source; its dependencies and configured repositories remain on stable. Temporary pip and npm build packages are removed with their dependency groups. These controls keep test tooling out of production without altering upstream Python assets or inventory to reduce scanner counts.

## Installer dependency boundaries

[Pip 26.3](https://github.com/pypa/pip/blob/26.3/NEWS.rst) was released on November 2. The [virtualenv 21.15.6 seed manifest](https://github.com/pypa/virtualenv/blob/21.15.6/src/virtualenv/seed/wheels/embed/__init__.py) selects its complete upstream wheel for Python 3.14; virtualenv 21.15.5 already selected the same wheel.

Inspection of all six published Buccaneerr runtime manifests confirms that the active pip 26.3 wheel vendors msgpack 1.2.4 and urllib3 2.8.0, including their upstream fixes. Its SHA-256 is `f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13`. It still includes the `pkg_resources` subset recorded as setuptools 70.3.0. A separate metadata-guided scan with the December 3 database reports three version-level entries against that subset: one HIGH, one MEDIUM, and one LOW. These are outside the whole-image totals. A version-level advisory against the complete setuptools distribution does not prove that all affected modules exist in that subset.

Keep the upstream SBOM unchanged and distinguish inactive inventory entries from the installed files. Standalone package upgrades do not replace code vendored inside a wheel.

### Python bootstrap wheel

The twelve published runtime manifests retain Alpine Python's separate `/usr/lib/python3.14/ensurepip/_bundled/pip-26.2.2-py3-none-any.whl`. Its SHA-256 is `fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70` on every supported architecture of both images and channels. The archive includes msgpack 1.1.2, urllib3 2.7.0, and `pkg_resources` recorded as setuptools 70.3.0. Privateerr does not invoke `python3 -m ensurepip`, but the upstream archive remains available to that command.

A metadata-guided scan of the wheel's unchanged `pip/_vendor/vendor.txt` with the December 3 database reports eight version-level entries: five HIGH, two MEDIUM, and one LOW. These entries are outside the whole-image counts and require code-path assessment, especially for the partial setuptools inventory.

Updating virtualenv does not replace this package-owned bootstrap wheel. The [Alpine stable Python 3.14.10-r2 package](https://pkgs.alpinelinux.org/package/v3.24/main/x86_64/python3) in the three Buccaneerr candidates retains the same archive and SHA-256. Preserve upstream assets and SBOMs, and reassess when a complete maintained Python package updates it; do not partially patch or rename a wheel to manufacture lower counts.

## Repeat the review

Scan an immutable runtime manifest digest with every severity, unfixed findings, and no repository exceptions:

```sh
trivy image --image-src remote --scanners vuln --detection-priority comprehensive --ignorefile /dev/null ghcr.io/scottgigawatt/privateerr@sha256:IMAGE-DIGEST
```

Replace `IMAGE-DIGEST` with the runtime manifest digest for the platform being reviewed. Repeat for Buccaneerr and every supported architecture. Retain the image identities, scanner version, and database timestamp.

For an offline audit, download and verify all configuration and layer blobs, then prepare one runtime descriptor per OCI layout. A multi-platform archive or requested platform flag alone does not establish which architecture Trivy examined. Check the reported architecture, ARM variant, and source revision against the selected manifest.

To repeat the separate bootstrap metadata check, extract the retained wheel into a disposable directory without executing or modifying it. Replace `EXTRACTED-WHEEL-DIRECTORY` with that directory and `TRIVY-CACHE-DIRECTORY` with the cache containing the recorded database:

```sh
trivy fs --scanners vuln --detection-priority comprehensive \
    --ignorefile /dev/null --file-patterns 'pip:(^|/)vendor\.txt$' \
    --cache-dir "TRIVY-CACHE-DIRECTORY" --skip-db-update "EXTRACTED-WHEEL-DIRECTORY"
```
