---
icon: material/shield-lock
landing: true
hide:
  - navigation
  - toc
  - path
---

<div class="landing-copy" markdown="1">

Privateerr
{ .landing-name }

# Chart a *private course.* { #privateerr-documentation }

Generate a PIA WireGuard configuration with Privateerr. Use it with Gluetun and qBittorrent or your own VPN client.

[Get started](https://github.com/scottgigawatt/privateerr/blob/main/README.md#quickstart){ .landing-primary }
[Generate WireGuard config](advanced-usage.md#generate-without-make){ .landing-secondary }

</div>

<div class="landing-guides" markdown="1">

## Get a working stack

Privateerr can refresh the WireGuard configuration after a sustained outage. Gluetun runs the VPN connection and qBittorrent uses it.

Clone the project, edit `.env`, and start the three published images. Finish by checking VPN health and signing in to qBittorrent. For a standalone WireGuard configuration, run Privateerr once and use the output with your VPN client.

## Run and maintain

- [Automatic recovery](automatic-recovery.md): check monitoring, choose a region, and diagnose failures.
- [Maintenance and images](advanced-usage.md): update, back up, stop, or use Make.
- [Support](SUPPORT.md) and [private vulnerability reporting](SECURITY.md).
- [Plundarr](https://scottgigawatt.github.io/plundarr/): generate a larger media stack using Privateerr.
- [Plundarrpedia](https://scottgigawatt.github.io/plundarrpedia/): follow the wider platform walkthrough.

## Build or contribute

Start with the [developer overview](development/privateerr/index.md), then use [architecture](development/privateerr/architecture.md), [testing](development/privateerr/testing.md), or the [Python reference](development/privateerr/reference/index.md) as needed. [Contributing](CONTRIBUTING.md) and [writing standards](documentation-style.md) explain project conventions.

</div>
