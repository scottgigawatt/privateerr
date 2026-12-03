#
# Copyright 2025-2026 Scott Gigawatt
#
# SPDX-License-Identifier: Apache-2.0
#
# test_supervisor.py: Verify recovery decisions and persistence without PIA or Docker.
#

"""Verify recovery decisions and persistence without PIA or Docker."""

import base64
import copy
import errno
import tempfile
import unittest
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from os import stat_result
from pathlib import Path
from unittest.mock import Mock, patch

from privateerr.client import APIUnavailable, CatalogUnavailable, Client
from privateerr.config import Config, ConfigurationError
from privateerr.diagnostics import FileOperationError
from privateerr.settings import (
    ConnectionSettings,
    InvalidSettings,
    Store,
    connection_settings,
    contains_settings,
)
from privateerr.supervisor import (
    Endpoint,
    GenerationFailed,
    Pending,
    Shutdown,
    Supervisor,
    select_endpoint,
)


def fixture(
    directory: Path, endpoint: str = "198.51.100.10", name: str = "example-one"
) -> ConnectionSettings:
    """Write matching test-only connection files with syntactically valid keys."""

    directory.mkdir(parents=True, exist_ok=True)

    # Use deterministic test bytes that pass key validation without any real credentials.
    key = base64.b64encode(bytes(range(32))).decode()
    (directory / "wg0.conf").write_text(
        f"[Interface]\nPrivateKey = {key}\nAddress = 10.0.0.2\n"
        f"[Peer]\nPublicKey = {key}\nEndpoint = {endpoint}:1337\n"
    )
    (directory / "privateerr.env").write_text(
        f"PIA_WG_SERVER_NAME={name}\nPIA_WG_ENDPOINT_IP={endpoint}\n"
        "PIA_WG_ENDPOINT_PORT=1337\nPIA_REGION_ID=ca\n"
    )

    # Parse the fixture through production validation rather than returning a fabricated result.
    return connection_settings(directory / "wg0.conf", directory / "privateerr.env")


def catalog() -> dict[str, object]:
    """Provide pinned, alternate, and non-forwarding regions for endpoint selection tests."""

    return {
        "regions": [
            {
                "id": region,
                "port_forward": forwarding,
                "servers": {
                    "wg": [
                        {"ip": f"198.51.100.{number}", "cn": f"example-{number}"}
                        for number in numbers
                    ]
                },
            }
            for region, forwarding, numbers in (
                ("ca", True, (10, 11)),
                ("ca_toronto", True, (12,)),
                ("no_pf", False, (13,)),
            )
        ]
    }


class ConfigTests(unittest.TestCase):
    """Keep legacy startup compatible while validating explicitly enabled recovery."""

    def test_legacy_environment_needs_no_recovery_options(self):
        """Ignore unused recovery settings when automatic recovery has not been enabled."""

        config = Config.from_environment(
            {
                "PRIVATEERR_GLUETUN_API_KEY": "invalid",  # pragma: allowlist secret
                "PRIVATEERR_RECOVERY_INTERVAL_SECONDS": "bad",
            }
        )
        self.assertFalse(config.recover)
        self.assertTrue(config.keepalive)
        self.assertEqual(config.environment["PREFERRED_REGION"], "ca")

    def test_invalid_settings_are_rejected_without_values(self):
        """Reject invalid timing ranges and unsupported boolean spellings."""

        for variable, value in (
            ("PRIVATEERR_GENERATION_TIMEOUT_SECONDS", "0"),
            ("PRIVATEERR_GENERATION_TIMEOUT_SECONDS", "10000"),
            ("PRIVATEERR_AUTO_RECOVER", "yes"),
            ("PRIVATEERR_KEEPALIVE", "yes"),
        ):
            with (
                self.subTest(variable=variable, value=value),
                self.assertRaises(ConfigurationError),
            ):
                Config.from_environment({variable: value})

    def test_one_shot_mode_preserves_long_running_defaults(self):
        """Only explicitly disabled keepalive and recovery select configuration-only startup."""

        self.assertFalse(Config.from_environment({}).one_shot)
        self.assertTrue(Config.from_environment({"PRIVATEERR_KEEPALIVE": "false"}).one_shot)
        self.assertFalse(
            Config.from_environment(
                {"PRIVATEERR_KEEPALIVE": "true", "PRIVATEERR_AUTO_RECOVER": "false"}
            ).one_shot
        )

    def test_forwarding_recovery_requires_explicit_settings(self):
        """Unused forwarding timing remains compatible with existing deployments."""

        env = {
            "PRIVATEERR_AUTO_RECOVER": "true",
            "PRIVATEERR_GLUETUN_API_KEY": "a" * 32,
            "PRIVATEERR_PORT_FORWARD_FAILURE_SECONDS": "bad",
        }
        self.assertFalse(Config.from_environment(env).recover_forwarding)
        env["PRIVATEERR_RECOVER_ON_PORT_FORWARD"] = "true"

        with self.assertRaisesRegex(ConfigurationError, "PIA_PF"):
            Config.from_environment(env)

        env["PIA_PF"] = "true"

        with self.assertRaisesRegex(ConfigurationError, "SECONDS"):
            Config.from_environment(env)

        del env["PRIVATEERR_PORT_FORWARD_FAILURE_SECONDS"]
        self.assertEqual(Config.from_environment(env).forwarding_failure_seconds, 300)

    def test_generation_validation_preserves_literal_credentials(self):
        """Accept upstream username case and literal password characters without normalization."""

        for username in ("p0000000", "P0000000"):
            with self.subTest(username_case=username[0]):
                environment = {"PIA_USER": username, "PIA_PASS": '"example-password"'}
                config = Config.from_environment(environment)
                config.validate_generation_inputs()
                self.assertEqual(config.environment["PIA_USER"], username)
                self.assertEqual(config.environment["PIA_PASS"], environment["PIA_PASS"])

    def test_recovery_requires_compatible_mode_and_valid_urls(self):
        """Validate recovery prerequisites and keep the API key out of configuration repr."""

        valid = {"PRIVATEERR_AUTO_RECOVER": "true", "PRIVATEERR_GLUETUN_API_KEY": "a" * 32}

        for override in (
            {"PRIVATEERR_KEEPALIVE": "false"},
            {"PIA_CONNECT": "true"},
            {"VPN_PROTOCOL": "openvpn"},
            {"PRIVATEERR_GLUETUN_API_KEY": "short"},  # pragma: allowlist secret
            {
                "PRIVATEERR_GLUETUN_URL": "http://user:password@host:8000",  # pragma: allowlist secret
            },
            {"PRIVATEERR_GLUETUN_URL": "http://host:99999"},
            {"PRIVATEERR_GLUETUN_HEALTH_URL": "http://host:9999/path"},
            {"PRIVATEERR_RECOVERY_INTERVAL_SECONDS": "-1"},
            {"PRIVATEERR_METADATA_PATH": "/elsewhere/privateerr.env"},
        ):
            with self.subTest(override=override), self.assertRaises(ConfigurationError):
                Config.from_environment(valid | override)

        self.assertNotIn("a" * 32, repr(Config.from_environment(valid)))


class RecoveryTests(unittest.TestCase):
    """Drive recovery decisions with controlled API state, files, and time."""

    def setUp(self):
        """Create distinct saved and candidate configurations with an initially unhealthy tunnel."""

        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = Config.from_environment(
            {
                "PRIVATEERR_BIN_HOME": str(Path(__file__).resolve().parents[2] / "docker"),
                "PIA_CONF_PATH": str(self.root / "saved/wg0.conf"),
                "PRIVATEERR_METADATA_PATH": str(self.root / "saved/privateerr.env"),
                "PRIVATEERR_HEALTHCHECK_MARKER": str(self.root / "ready"),
                "PRIVATEERR_AUTO_RECOVER": "true",
                "PRIVATEERR_GLUETUN_API_KEY": "a" * 32,
                "PRIVATEERR_RECOVERY_FAILURE_SECONDS": "2",
                "PRIVATEERR_RECOVERY_COOLDOWN_SECONDS": "5",
                "AUTOCONNECT": "false",
                "PIA_PF": "true",
            }
        )

        # Separate the published pair from the replacement so premature writes are observable.
        self.original = fixture(self.root / "saved")
        self.candidate = fixture(self.root / "candidate", "198.51.100.11", "example-two")
        self.store = Store(self.config)
        self.client = Mock(spec=Client)
        self.provider: dict[str, object] = {**self.original["provider"], "name": "custom"}

        # Model API readback separately from disk so tests can simulate an uncertain update.
        self.active: Mapping[str, object] = {
            **copy.deepcopy(self.original),
            "type": "wireguard",
            "provider": self.provider,
        }
        self.api_status = "running"

        def response(route: str) -> Mapping[str, object]:
            """Return the current simulated status or connection settings for each API probe."""

            return {"status": self.api_status} if route.endswith("status") else self.active

        self.client.get.side_effect = response
        self.client.healthy.return_value = False
        self.client.catalog.return_value = catalog()
        self.generator = Mock()

        @contextmanager
        def generate(endpoint: Endpoint | None = None) -> Generator[Path]:
            """Expose the prepared candidate through the production generator context contract."""

            yield self.root / "candidate"

        self.generator.generate.side_effect = generate

        # Advance an injected monotonic clock explicitly; recovery timing never needs real sleeps.
        self.now = 0
        self.supervisor = Supervisor(
            self.config, self.store, self.client, self.generator, clock=lambda: self.now
        )

    def test_duplicate_mismatched_and_invalid_fields(self):
        """Reject ambiguous fields, unsafe values, and disagreement between connection files."""

        for filename, text in (
            ("privateerr.env", "PIA_WG_ENDPOINT_PORT=1337\n"),
            ("wg0.conf", "PrivateKey=invalid\n"),
        ):
            fixture(self.root / "candidate")

            with (self.root / "candidate" / filename).open("a") as output:
                output.write(text)

            with self.assertRaises(InvalidSettings):
                self.store.candidate_settings(self.root / "candidate")

        # Reject malformed addresses and shell syntax as data before any candidate can be applied.
        for endpoint in ("999.1.1.1", "$(touch unsafe)"):
            with self.assertRaises(InvalidSettings):
                fixture(self.root / "invalid", endpoint)

        fixture(self.root / "candidate")

        # Individually valid files must still agree on the selected endpoint port.
        metadata = self.root / "candidate/privateerr.env"
        metadata.write_text(metadata.read_text().replace("1337", "1338"))

        with self.assertRaises(InvalidSettings):
            self.store.candidate_settings(self.root / "candidate")

    def test_partial_publication_finishes_after_restart(self):
        """Complete an interrupted pair replacement from retained source files on startup."""

        original_replace = Path.replace

        def interrupted(path: Path, target: Path) -> Path:
            """Fail metadata replacement after allowing the first file replacement to proceed."""

            if target == self.config.metadata_path:
                raise OSError("interrupted")

            return original_replace(path, target)

        with patch.object(Path, "replace", interrupted), self.assertRaises(OSError):
            self.store.publish(self.root / "candidate")

        self.assertTrue((self.store.journal / "ready").exists())

        # A new store must finish publication from the retained complete source copies.
        Store(self.config).resume()
        self.assertEqual(self.store.saved_settings(), self.candidate)
        self.assertFalse(self.store.journal.exists())

    def test_invalid_journal_reuses_valid_saved_pair_and_preserves_pending_update(self):
        """An unusable journal must not block startup or discard an uncertain API update."""

        self.store.retain(self.root / "candidate", self.store.journal)
        self.store.retain(self.root / "candidate", self.store.pending)
        (self.store.journal / "wg0.conf").write_text("PrivateKey=private-journal-detail\n")
        saved = self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()
        pending = {path: path.read_bytes() for path in self.store.pending.iterdir()}
        self.supervisor.wait = Mock(side_effect=Shutdown)

        with self.assertLogs("privateerr", level="WARNING") as logged, self.assertRaises(Shutdown):
            self.supervisor.run()

        output = "\n".join(logged.output)
        self.assertIn("Discarded invalid interrupted-save files", output)
        self.assertNotIn("private-journal-detail", output)
        self.assertNotIn(self.candidate["wireguard"]["private_key"], output)
        self.assertFalse(self.store.journal.exists())
        self.assertEqual(
            saved, (self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes())
        )
        self.assertEqual(pending, {path: path.read_bytes() for path in pending})

        self.assertTrue(self.config.marker.exists())
        self.generator.generate.assert_not_called()
        self.client.get.assert_not_called()
        self.client.apply.assert_not_called()

        # The retained API candidate can still be confirmed and published after startup.
        self.client.get.side_effect = None
        self.client.get.return_value = self.candidate
        self.client.healthy.return_value = True
        self.assertEqual(self.supervisor.resolve_pending(), Pending.RESOLVED)
        self.assertEqual(self.store.saved_settings(), self.candidate)

    def test_missing_or_wrong_type_journal_files_are_discarded(self):
        """Treat a missing source or a directory in place of either source as unusable copies."""

        for name in ("wg0.conf", "privateerr.env"):
            for directory in (False, True):
                with self.subTest(name=name, directory=directory):
                    self.store.retain(self.root / "candidate", self.store.journal)
                    invalid = self.store.journal / name
                    invalid.unlink()

                    if directory:
                        invalid.mkdir()

                    with self.assertLogs("privateerr", level="WARNING"):
                        self.store.resume()

                    self.assertFalse(self.store.journal.exists())
                    self.assertEqual(self.store.saved_settings(), self.original)

    def test_journal_storage_faults_preserve_recovery_files(self):
        """An unreadable journal is not proof of invalid contents and must not be deleted."""

        self.store.retain(self.root / "candidate", self.store.journal)

        for code in (errno.EACCES, errno.EROFS, errno.EIO):
            error = FileOperationError(
                "read configuration", self.store.journal / "wg0.conf", OSError(code, "private")
            )

            with (
                self.subTest(code=code),
                patch.object(self.store, "candidate_settings", side_effect=error),
                self.assertRaises(FileOperationError) as caught,
            ):
                self.store.resume()

            self.assertIs(caught.exception, error)
            self.assertTrue((self.store.journal / "ready").is_file())
            self.assertEqual(self.store.saved_settings(), self.original)

    def test_journal_marker_inspection_faults_preserve_all_source_files(self):
        """A failed marker inspection must not turn a complete journal into an incomplete copy."""

        self.store.retain(self.root / "candidate", self.store.journal)
        retained = {path: path.read_bytes() for path in self.store.journal.iterdir()}
        original_stat = Path.stat

        for code in (errno.EACCES, errno.EIO):

            def inspect(
                path: Path, *, follow_symlinks: bool = True, error_code: int = code
            ) -> stat_result:
                """Fail only the journal marker inspection, leaving source-file access available."""

                if path == self.store.journal / "ready":
                    raise OSError(error_code, "private-marker-detail")

                return original_stat(path, follow_symlinks=follow_symlinks)

            with (
                self.subTest(code=code),
                patch.object(Path, "stat", inspect),
                self.assertRaises(FileOperationError) as caught,
            ):
                self.store.resume()

            diagnostic = caught.exception.diagnostic()
            self.assertIn("inspect recovery journal marker", diagnostic)
            self.assertEqual(caught.exception.errno, code)
            self.assertNotIn("private-marker-detail", diagnostic)
            self.assertEqual(retained, {path: path.read_bytes() for path in retained})
            self.assertEqual(self.store.saved_settings(), self.original)

    def test_incomplete_journal_cleanup_fault_is_reported(self):
        """Startup must report a failed reset instead of leaving an unusable journal silently."""

        self.store.journal.mkdir()
        (self.store.journal / "wg0.conf").write_text("incomplete")

        # Fail inside real removal so the test detects accidental suppression of cleanup errors.
        for code in (errno.EACCES, errno.EROFS):
            with (
                self.subTest(code=code),
                patch(
                    "privateerr.settings.shutil.os.scandir", side_effect=OSError(code, "private")
                ),
                self.assertRaises(FileOperationError) as caught,
            ):
                self.store.resume()

            self.assertIn("discard incomplete recovery journal", caught.exception.diagnostic())
            self.assertEqual(caught.exception.errno, code)
            self.assertTrue((self.store.journal / "wg0.conf").exists())
            self.assertEqual(self.store.saved_settings(), self.original)

    def test_invalid_journal_cleanup_failure_preserves_saved_files(self):
        """Report a failed journal reset without replacing the saved configuration."""

        self.store.retain(self.root / "candidate", self.store.journal)
        (self.store.journal / "wg0.conf").write_text("invalid")

        with (
            patch(
                "privateerr.settings.shutil.rmtree",
                side_effect=PermissionError(errno.EACCES, "private-cleanup-detail"),
            ),
            self.assertRaises(FileOperationError) as caught,
        ):
            self.store.resume()

        self.assertIn("discard invalid recovery journal", caught.exception.diagnostic())
        self.assertNotIn("private-cleanup-detail", caught.exception.diagnostic())
        self.assertTrue(self.store.journal.exists())
        self.assertFalse(self.config.marker.exists())
        self.assertEqual(self.store.saved_settings(), self.original)

    def test_valid_journal_publication_fault_preserves_source_files(self):
        """A destination failure must not be classified as an invalid source journal."""

        self.store.retain(self.root / "candidate", self.store.journal)
        retained = {path: path.read_bytes() for path in self.store.journal.iterdir()}

        with (
            patch.object(Path, "replace", side_effect=FileNotFoundError(errno.ENOENT, "private")),
            self.assertRaises(FileOperationError) as caught,
        ):
            self.store.resume()

        self.assertIn("publish configuration", caught.exception.diagnostic())
        self.assertEqual(retained, {path: path.read_bytes() for path in retained})
        self.assertEqual(self.store.saved_settings(), self.original)

    def test_invalid_journal_and_saved_pair_generate_before_readiness(self):
        """Regenerate unusable saved files through the existing startup generation path."""

        self.store.retain(self.root / "candidate", self.store.journal)
        (self.store.journal / "wg0.conf").write_text("invalid")
        self.config.config_path.write_text("invalid saved configuration")
        self.supervisor.wait = Mock(side_effect=Shutdown)

        with self.assertLogs("privateerr", level="WARNING"), self.assertRaises(Shutdown):
            self.supervisor.run()

        self.assertFalse(self.store.journal.exists())
        self.generator.generate.assert_called_once_with()
        self.assertEqual(self.store.saved_settings(), self.candidate)
        self.assertTrue(self.config.marker.exists())
        self.client.get.assert_not_called()
        self.client.apply.assert_not_called()

    def test_incomplete_copies_are_discarded(self):
        """Discard unfinished staging copies without changing the valid published pair."""

        for directory in (self.store.journal, self.store.pending):
            directory.mkdir()
            (directory / "wg0.conf").write_text("partial")

        self.store.resume()
        self.assertEqual(self.supervisor.resolve_pending(), Pending.RESOLVED)
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.original)

    def test_only_pia_server_names_ignore_case(self):
        """Preserve the list shape and reject changes to identities, addresses, or keys."""

        expected = copy.deepcopy(self.original)
        expected["provider"]["server_selection"]["names"] = ["Example-One", "Example-Two"]
        active = copy.deepcopy(expected)
        selection = active["provider"]["server_selection"]
        selection["names"] = ["example-one", "example-two"]
        self.assertTrue(contains_settings(active, expected))

        for names in (
            ["example-two", "example-one"],
            ["example-one"],
            ["example-one", "other"],
        ):
            with self.subTest(names=names):
                selection["names"] = names
                self.assertFalse(contains_settings(active, expected))

        selection["names"] = ["example-one", "example-two"]
        endpoint = selection["wireguard"]
        endpoint["public_key"] = endpoint["public_key"].swapcase()
        self.assertFalse(contains_settings(active, expected))

        endpoint["public_key"] = expected["provider"]["server_selection"]["wireguard"]["public_key"]
        endpoint["endpoint_ip"] = "198.51.100.99"
        self.assertFalse(contains_settings(active, expected))

        # A malformed response must not match a saved server list.
        for names, expected_name in (
            ("example-one", "Example-One"),
            ([None], "Example-One"),
            (["Example-\u00c9"], "example-\u00e9"),
            ([123], "Example-One"),
        ):
            with self.subTest(names=names):
                self.assertFalse(
                    contains_settings(
                        {"provider": {"server_selection": {"names": names}}},
                        {"provider": {"server_selection": {"names": [expected_name]}}},
                    )
                )

        # The same field name elsewhere is not a PIA server selection.
        self.assertFalse(contains_settings({"names": ["example-one"]}, {"names": ["Example-One"]}))

    def test_uncertain_update_waits_for_matching_settings_and_health(self):
        """Retain an uncertain candidate until both API readback and health confirm success."""

        self.candidate = fixture(self.root / "candidate", "198.51.100.11", "Example-Two")
        self.store.retain(self.root / "candidate", self.store.pending)

        # An unreachable API cannot establish whether the submitted update took effect.
        self.client.get.side_effect = APIUnavailable
        self.assertEqual(self.supervisor.resolve_pending(), Pending.UNAVAILABLE)
        self.assertTrue(self.store.pending.exists())
        self.client.get.side_effect = None

        # Gluetun can normalize names on readback; the tunnel must still be healthy.
        active_candidate = copy.deepcopy(self.candidate)
        active_candidate["provider"]["server_selection"]["names"] = ["example-two"]
        self.client.get.return_value = active_candidate
        self.assertEqual(self.supervisor.resolve_pending(), Pending.UNHEALTHY)
        self.assertEqual(self.store.saved_settings(), self.original)
        self.client.healthy.return_value = True

        # Publish only after both the active connection and tunnel health confirm the candidate.
        self.assertEqual(self.supervisor.resolve_pending(), Pending.RESOLVED)
        self.assertEqual(self.store.saved_settings(), self.candidate)
        self.assertFalse(self.store.pending.exists())

    def test_rejected_candidate_keeps_saved_pair(self):
        """Discard an unapplied candidate when API readback still identifies the saved connection."""

        self.store.retain(self.root / "candidate", self.store.pending)
        self.assertEqual(self.supervisor.resolve_pending(), Pending.RESOLVED)
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.original)

    def test_only_sustained_outages_recover_with_exponential_backoff(self):
        """Distinguish a continuing outage from healthy, stopped, or unreachable control states."""

        for scenario in ("healthy", "transient", "stopped", "unavailable", "sustained", "cycling"):
            with self.subTest(scenario=scenario):
                self.supervisor = Supervisor(
                    self.config, self.store, self.client, self.generator, clock=lambda: self.now
                )
                attempts: list[int] = []
                self.supervisor.recover = lambda attempts=attempts: attempts.append(self.now)

                # Feed the same twenty-second timeline with stable, interrupted, and unavailable health signals.
                for self.now in range(20):
                    self.api_status = (
                        "stopped"
                        if scenario == "stopped" or (scenario == "cycling" and self.now % 3 == 0)
                        else "running"
                    )
                    self.client.healthy.return_value = scenario == "healthy" or (
                        scenario == "transient" and self.now >= 1
                    )

                    if scenario == "unavailable":
                        self.client.get.side_effect = APIUnavailable
                    else:
                        self.client.get.return_value = {"status": self.api_status}
                        self.client.get.side_effect = None

                    self.supervisor.step()

                if scenario == "sustained":
                    # The failure threshold is two seconds; successive retry delays are five and ten seconds.
                    self.assertEqual(attempts, [2, 7, 17])
                elif scenario == "cycling":
                    self.assertTrue(attempts)
                else:
                    self.assertEqual(attempts, [])

    def test_retry_delay_caps_and_health_resets_failure_state(self):
        """Bound repeated retry delays and reset outage tracking once the tunnel is healthy."""

        self.supervisor.recover = Mock(side_effect=GenerationFailed)
        self.supervisor.delay = 3500
        self.supervisor.step()
        self.now = 2
        self.supervisor.step()

        # Repeated failures cap the delay at one hour rather than increasing it without limit.
        self.assertEqual(self.supervisor.delay, 3600)
        self.client.healthy.return_value = True
        self.supervisor.step()

        # A healthy probe clears the outage and restores the configured initial retry delay.
        self.assertIsNone(self.supervisor.failed_since)
        self.assertEqual(self.supervisor.delay, 5)

    def test_region_and_forwarding_selection(self):
        """Honor pinning and forwarding restrictions while avoiding previously failed endpoints."""

        failed = {"198.51.100.10"}

        def choose(pinned: bool = True, forwarding: bool = True) -> str:
            """Select from the fixture catalog using the current failed-endpoint set."""

            endpoint = select_endpoint(
                catalog(), "ca", "198.51.100.10", failed, pinned=pinned, forwarding=forwarding
            )

            if pinned:
                self.assertEqual(endpoint.region_id, "ca")

            return endpoint.ip

        # Pinned selection stays in the chosen region even after every local endpoint has failed.
        self.assertEqual(choose(), "198.51.100.11")
        failed.add("198.51.100.11")
        self.assertEqual(choose(), "198.51.100.10")

        # Automatic selection may cross regions but must still honor port-forwarding eligibility.
        self.assertEqual(choose(pinned=False), "198.51.100.12")
        failed.add("198.51.100.12")
        self.assertEqual(choose(pinned=False), "198.51.100.10")
        self.assertEqual(choose(pinned=False, forwarding=False), "198.51.100.13")

        with self.assertRaises(GenerationFailed):
            select_endpoint(
                catalog(), "missing", "198.51.100.10", failed, pinned=True, forwarding=True
            )

    def enable_forwarding_recovery(
        self, alternatives: tuple[int, ...] = (11, 12, 13), *, current_name: str = "example-one"
    ) -> None:
        """Expose distinct addresses with shared names in a single eligible region."""

        self.supervisor.config = replace(
            self.config, recover_forwarding=True, forwarding_failure_seconds=5
        )
        self.provider["port_forwarding"] = {"enabled": True, "provider": "private internet access"}
        self.client.healthy.return_value = True
        self.client.has_forwarded_port.return_value = False
        self.client.catalog.return_value = {
            "regions": [
                {
                    "id": region,
                    "port_forward": True,
                    "servers": {
                        "wg": [
                            {
                                "ip": f"198.51.100.{n}",
                                "cn": current_name if n == 10 else "example-two",
                            }
                            for n in addresses
                        ]
                    },
                }
                for region, addresses in (("elsewhere", (20,)), ("ca", (10, *alternatives)))
            ]
        }

    def test_assigned_lease_skips_sensitive_settings(self):
        """A healthy tunnel with a port needs no read of Gluetun's secret-bearing settings."""

        self.enable_forwarding_recovery()
        self.client.has_forwarded_port.return_value = True
        self.supervisor.step()

        self.client.get.assert_called_once_with("/v1/vpn/status")
        self.client.has_forwarded_port.assert_called_once_with()
        self.client.apply.assert_not_called()

    def test_forwarding_switch_and_uncertain_update(self):
        """A healthy tunnel with a sustained empty lease can switch once and reconcile a lost reply."""

        # Gluetun lowercases live names on startup, while disk and the PIA catalog keep their case.
        self.original = fixture(self.root / "saved", name="Example-One")
        self.enable_forwarding_recovery(current_name="Example-One")
        self.supervisor.config = replace(self.supervisor.config, forwarding_failure_seconds=120)

        self.client.apply.side_effect = APIUnavailable("request timed out")
        self.supervisor.step()
        self.now = 119
        self.supervisor.step()
        self.generator.generate.assert_not_called()
        self.now = 120
        self.supervisor.step()
        self.generator.generate.assert_called_once_with(
            Endpoint("198.51.100.11", "example-two", "ca")
        )
        self.client.apply.assert_called_once_with(self.candidate)
        self.assertEqual(self.store.saved_settings(), self.original)
        self.assertTrue(self.store.pending.exists())

        # Matching readback publishes the applied registration before its new lease arrives.
        self.active = {
            **self.active,
            **self.candidate,
            "provider": {**self.provider, **self.candidate["provider"]},
        }
        self.now = 121
        self.supervisor.step()
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.candidate)
        self.client.has_forwarded_port.return_value = True
        self.now = 132

        with self.assertLogs("privateerr", level="INFO") as captured:
            self.supervisor.step()

        self.assertIn("forwarded port again", " ".join(captured.output))
        self.assertEqual(self.supervisor.forwarding_attempts, 0)
        self.client.apply.assert_called_once()

    def test_forwarding_switch_budget_resets_only_after_a_confirmed_lease(self):
        """Confirm two replacements, preserve the second, and reopen selection after a lease."""

        self.enable_forwarding_recovery()

        @contextmanager
        def generate(endpoint: Endpoint) -> Generator[Path]:
            """Stage the endpoint actually selected so each readback identifies a different tunnel."""

            stage = self.root / "candidate"
            fixture(stage, endpoint.ip, endpoint.name)
            yield stage

        def apply(settings: ConnectionSettings) -> None:
            """Expose the submitted connection on the next Gluetun settings readback."""

            self.active = {
                **self.active,
                **settings,
                "provider": {**self.provider, **settings["provider"]},
            }

        self.generator.generate.side_effect = generate
        self.client.apply.side_effect = apply
        self.supervisor.step()

        # Each new registration gets a full lease window, including after successful publication.
        for submitted_at, address in ((5, "198.51.100.11"), (11, "198.51.100.12")):
            self.now = submitted_at - 1
            self.supervisor.step()
            self.assertFalse(self.store.pending.exists())
            self.now = submitted_at
            self.supervisor.step()
            self.assertTrue(self.store.pending.exists())

            self.now += 1
            self.supervisor.step()
            self.assertFalse(self.store.pending.exists())
            saved = self.store.saved_settings()["provider"]["server_selection"]
            self.assertEqual(saved["wireguard"]["endpoint_ip"], address)

        # Even with a third unused alternative, a continuing empty lease cannot trigger a third PUT.
        self.now = 100
        self.supervisor.step()
        self.assertEqual(self.client.apply.call_count, 2)
        self.assertEqual(self.generator.generate.call_count, 2)

        # An assigned lease closes this incident. A later outage can revisit the original address.
        self.client.has_forwarded_port.return_value = True
        self.now = 101
        self.supervisor.step()
        self.client.has_forwarded_port.return_value = False
        self.now = 102
        self.supervisor.step()
        self.assertEqual(self.client.apply.call_count, 2)
        self.now = 107
        self.supervisor.step()
        self.assertEqual(self.client.apply.call_count, 3)
        self.client.apply.assert_called_with(self.original)

    def test_lease_arriving_during_candidate_retention_cancels_switch(self):
        """A port acquired while the candidate is written must preserve the running registration."""

        self.enable_forwarding_recovery()
        self.supervisor.step()
        retain = self.store.retain

        def retain_while_lease_arrives(source: Path, destination: Path) -> ConnectionSettings:
            """Let the real journal reach its ready state before Gluetun acquires the lease."""

            candidate = retain(source, destination)
            self.assertTrue((destination / "ready").is_file())
            self.client.has_forwarded_port.return_value = True
            return candidate

        with patch.object(self.store, "retain", side_effect=retain_while_lease_arrives) as retained:
            self.now = 5
            self.supervisor.step()

        retained.assert_called_once()
        self.client.apply.assert_not_called()
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.original)
        self.assertEqual(self.supervisor.forwarding_attempts, 0)

    def test_failed_final_lease_read_discards_candidate_before_submit(self):
        """A denied final lease check cannot submit a candidate or leave it pending on disk."""

        self.enable_forwarding_recovery()
        self.client.has_forwarded_port.side_effect = [
            False,
            False,
            APIUnavailable("HTTP response rejected", 403),
        ]
        self.supervisor.step()

        with patch.object(self.store, "retain", wraps=self.store.retain) as retained:
            self.now = 5
            self.supervisor.step()

        retained.assert_called_once()
        self.client.apply.assert_not_called()
        self.assertFalse(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.original)
        self.assertEqual(self.supervisor.forwarding_attempts, 1)

    def test_operator_change_during_generation_cancels_forwarding_switch(self):
        """An independently changed Gluetun configuration wins over a prepared replacement."""

        self.enable_forwarding_recovery()
        self.supervisor.step()
        self.now = 5
        self.client.get.side_effect = [
            {"status": "running"},
            self.active,
            {"status": "running"},
            {**self.active, "provider": {"name": "other"}},
        ]
        self.supervisor.step()
        self.generator.generate.assert_called_once()
        self.client.apply.assert_not_called()
        self.assertFalse(self.store.pending.exists())

    def test_forwarding_opt_in_preserves_tunnel_outage_recovery(self):
        """An unhealthy tunnel uses the original recovery threshold without waiting for a lease."""

        self.enable_forwarding_recovery()
        self.client.healthy.return_value = False
        self.supervisor.step()
        self.now = self.config.failure_seconds
        self.supervisor.step()
        self.client.has_forwarded_port.assert_not_called()
        self.client.apply.assert_called_once_with(self.candidate)

    def test_forwarding_requires_continuous_observations(self):
        """A denied lease read, operator stop, and unhealthy tunnel each break the observation window."""

        self.enable_forwarding_recovery()
        self.supervisor.step()
        self.now = 5
        self.client.has_forwarded_port.side_effect = APIUnavailable("HTTP response rejected", 403)
        self.supervisor.step()
        self.client.has_forwarded_port.side_effect = None
        self.now = 10
        self.supervisor.step()
        self.now = 15
        self.api_status = "stopped"
        self.supervisor.step()
        self.now = 25
        self.api_status = "running"
        self.supervisor.step()
        self.now = 26
        self.client.healthy.return_value = False
        self.supervisor.step()
        self.now = 36
        self.client.healthy.return_value = True
        self.supervisor.step()
        self.generator.generate.assert_not_called()
        self.now = 41
        self.supervisor.step()
        self.client.apply.assert_called_once()

    def test_forwarding_attempt_budget_survives_preparation_failure(self):
        """Charge failed generations to the incident and skip every previously attempted address."""

        self.enable_forwarding_recovery()
        self.generator.generate.side_effect = GenerationFailed(
            "PIA generation exceeded its deadline."
        )

        for self.now in (0, 5, 10, 15, 20, 25, 100):
            self.supervisor.step()

        self.assertEqual(
            [c.args[0].ip for c in self.generator.generate.call_args_list],
            ["198.51.100.11", "198.51.100.12"],
        )
        self.client.apply.assert_not_called()

    def test_forwarding_never_reuses_current_or_crosses_region(self):
        """A healthy tunnel in an exhausted region stays on its current address, even in automatic mode."""

        self.enable_forwarding_recovery(alternatives=())
        self.config.environment["AUTOCONNECT"] = "true"
        self.supervisor.step()
        self.now = 10
        self.supervisor.step()
        self.client.catalog.assert_called_once()
        self.generator.generate.assert_not_called()

    def test_forwarding_region_requires_agreeing_pin_or_unique_identity(self):
        """An old first-match region label cannot authorize crossing an operator's region boundary."""

        self.enable_forwarding_recovery()

        # Stop after selection so each case retains the same original registration.
        self.generator.generate.side_effect = GenerationFailed(
            "PIA generation exceeded its deadline."
        )
        metadata = self.config.metadata_path
        original_metadata = metadata.read_text()

        for pinned, saved_region, shared, other_forwards, permitted in (
            (False, "ca", True, True, False),
            (False, "ca", True, False, False),
            (False, "ca", False, True, True),
            (True, "elsewhere", True, True, False),
            (True, "ca", True, True, True),
            (True, "unknown", True, True, False),
            (True, "unknown", False, True, True),
        ):
            with self.subTest(
                pinned=pinned, region=saved_region, shared=shared, forwards=other_forwards
            ):
                metadata.write_text(
                    original_metadata.replace("PIA_REGION_ID=ca", f"PIA_REGION_ID={saved_region}")
                )
                self.config.environment["AUTOCONNECT"] = "false" if pinned else "true"
                active_endpoint = {"ip": "198.51.100.10", "cn": "example-one"}
                alternative = {"ip": "198.51.100.11", "cn": "example-two"}
                self.client.catalog.return_value = {
                    "regions": [
                        {
                            "id": "ca",
                            "port_forward": True,
                            "servers": {"wg": [active_endpoint, alternative]},
                        },
                        {
                            "id": "elsewhere",
                            "port_forward": other_forwards,
                            "servers": {"wg": [active_endpoint] if shared else []},
                        },
                    ]
                }

                # Each case starts with an independent incident and a fresh selection budget.
                self.generator.reset_mock()
                supervisor = Supervisor(
                    self.supervisor.config,
                    self.store,
                    self.client,
                    self.generator,
                    clock=lambda: self.now,
                )
                self.now = 0
                supervisor.step()
                self.now = 5
                supervisor.step()

                if permitted:
                    self.generator.generate.assert_called_once_with(
                        Endpoint("198.51.100.11", "example-two", "ca")
                    )
                else:
                    self.generator.generate.assert_not_called()

    def test_forwarding_respects_dedicated_ip_and_effective_provider(self):
        """Dedicated-IP and disabled forwarding configurations cannot trigger a switch."""

        self.enable_forwarding_recovery()
        self.config.environment["DIP_TOKEN"] = "dedicated-example"
        self.supervisor.step()
        self.now = 10
        self.supervisor.step()
        self.client.has_forwarded_port.assert_not_called()
        self.config.environment["DIP_TOKEN"] = "no"
        self.provider["port_forwarding"] = {"enabled": False, "provider": "private internet access"}
        self.supervisor.step()
        self.now = 20
        self.supervisor.step()
        self.client.catalog.assert_not_called()
        self.generator.generate.assert_not_called()
        self.client.apply.assert_not_called()

    def test_dedicated_ip_delegates_selection_to_upstream(self):
        """Leave dedicated-IP endpoint selection with the upstream PIA setup scripts."""

        self.config.environment["DIP_TOKEN"] = "dedicated-example"
        self.supervisor.recover()
        self.generator.generate.assert_called_once_with(None)
        self.client.catalog.assert_not_called()

    def test_timed_out_apply_retains_candidate_across_supervisor_restart(self):
        """Resolve an uncertain API update after a new supervisor reads the retained candidate."""

        self.client.apply.side_effect = APIUnavailable
        self.supervisor.recover()
        self.assertTrue((self.store.pending / "ready").is_file())
        self.assertEqual(self.store.saved_settings(), self.original)

        # Simulate a successful server-side update whose HTTP acknowledgement was lost.
        self.active = self.candidate
        self.client.healthy.return_value = True
        restarted = Supervisor(self.config, Store(self.config), self.client, self.generator)
        self.assertEqual(restarted.resolve_pending(), Pending.RESOLVED)
        self.assertEqual(self.store.saved_settings(), self.candidate)

    def test_generation_rechecks_operator_stop_and_recovered_tunnel(self):
        """Skip applying a replacement when tunnel state changes during generation."""

        for status, healthy in (("stopped", False), ("starting", False), ("running", True)):
            with self.subTest(status=status, healthy=healthy):
                self.api_status = status
                self.client.healthy.return_value = healthy

                # Generation may finish after an operator stop or a tunnel recovery; recheck before applying.
                self.supervisor.recover()
                self.client.apply.assert_not_called()
                self.assertFalse(self.store.pending.exists())

    def test_malformed_provider_waits_for_retry_without_generating(self):
        """Reject unexpected API shapes without crashing monitoring or replacing saved files."""

        # Supply two status probes followed by malformed settings when recovery becomes due.
        self.client.get.side_effect = [
            {"status": "running"},
            {"status": "running"},
            {"type": "wireguard", "provider": []},
        ]
        self.supervisor.step()
        self.now = self.config.failure_seconds
        self.supervisor.step()

        self.generator.generate.assert_not_called()
        self.assertEqual(self.store.saved_settings(), self.original)
        self.assertGreater(self.supervisor.next_attempt, self.now)

    def test_wrong_provider_never_generates(self):
        """Reject incompatible Gluetun providers before making another PIA registration."""

        self.provider["name"] = "other"

        with self.assertRaises(GenerationFailed):
            self.supervisor.recover()

        self.generator.generate.assert_not_called()

    def test_startup_reuses_saved_pair_and_reports_readiness_before_probing(self):
        """Make valid saved files ready for Gluetun before recovery monitoring begins."""

        def stop_after_grace(seconds: float) -> None:
            """Assert startup ordering and stop the otherwise persistent monitoring loop."""

            self.assertTrue(self.config.marker.exists())
            self.assertTrue((self.root / "scripts/gluetun-entrypoint-wrapper.sh").is_file())
            self.assertTrue((self.root / "scripts/qbittorrent-port-forwarding.sh").is_file())
            self.assertEqual(seconds, self.config.failure_seconds)
            raise Shutdown

        # Stop at the grace-period boundary to prove readiness precedes the first API probe.
        self.supervisor.wait = stop_after_grace

        with self.assertRaises(Shutdown):
            self.supervisor.run()

        self.generator.generate.assert_not_called()
        self.client.get.assert_not_called()
        self.assertNotIn("PIA_USER", self.config.environment)
        self.assertNotIn("PIA_PASS", self.config.environment)

    def test_unwritable_reused_pair_warns_without_blocking_readiness(self):
        """Existing deployments can start Gluetun while reporting degraded recovery."""

        before = self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()
        error = FileOperationError(
            "check recovery write access",
            self.config.config_path.parent,
            PermissionError(errno.EACCES, "secret-detail"),
        )
        self.supervisor.wait = Mock(side_effect=Shutdown)

        with (
            patch("privateerr.supervisor.check_recovery_directory", side_effect=error),
            self.assertLogs("privateerr", level="INFO") as logged,
            self.assertRaises(Shutdown),
        ):
            self.supervisor.run()

        output = "\n".join(logged.output)
        self.assertIn("permission denied", output)
        self.assertIn("Continuing with saved configuration", output)
        self.assertIn("VPN region: ca", output)
        self.assertNotIn("secret-detail", output)
        self.assertTrue(self.config.marker.exists())
        self.assertEqual(
            before, (self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes())
        )
        self.generator.generate.assert_not_called()

    def test_script_installation_failure_blocks_readiness_and_generation(self):
        """Valid saved VPN files cannot make an incomplete Gluetun integration ready."""

        error = FileOperationError(
            "install Gluetun scripts", self.root / "scripts", OSError(errno.EROFS, "private")
        )

        with (
            patch("privateerr.supervisor.install_gluetun_scripts", side_effect=error),
            self.assertRaises(FileOperationError),
        ):
            self.supervisor.run()

        self.assertFalse(self.config.marker.exists())
        self.generator.generate.assert_not_called()
        self.client.get.assert_not_called()

    def test_first_generation_fails_with_specific_storage_error(self):
        """An unusable output directory must fail before contacting PIA on first generation."""

        # A fresh recovery-enabled deployment has neither half of the saved pair.
        config = self.config
        config.config_path.unlink()
        config.metadata_path.unlink()
        error = FileOperationError(
            "check recovery write access",
            config.config_path.parent,
            OSError(errno.EROFS, "secret-detail"),
        )

        with (
            patch("privateerr.supervisor.check_recovery_directory", side_effect=error),
            self.assertRaises(FileOperationError),
        ):
            Supervisor(config, self.store, self.client, self.generator).run()

        self.generator.generate.assert_not_called()
        self.assertFalse(config.marker.exists())

    def test_recovery_permission_error_reports_retry_and_preserves_pair(self):
        """A staged-write failure identifies storage and leaves published files untouched."""

        self.generator.generate.side_effect = FileOperationError(
            "generate replacement files",
            self.config.config_path.parent,
            PermissionError(errno.EACCES, "secret-detail"),
        )
        self.supervisor.step()
        self.now = self.config.failure_seconds

        with self.assertLogs("privateerr", level="WARNING") as logged:
            self.supervisor.step()

        output = "\n".join(logged.output)
        self.assertIn("permission denied", output)
        self.assertIn("next recovery attempt in 5 seconds", output)
        self.assertNotIn("secret-detail", output)
        self.client.apply.assert_not_called()
        self.assertEqual(self.store.saved_settings(), self.original)

    def test_pending_publication_error_is_not_reported_as_api_failure(self):
        """Preserve pending state after an applied update whose local publication fails."""

        self.supervisor.recover()
        self.active = self.candidate
        self.client.healthy.return_value = True

        # Fail the real publication boundary after retention and API acceptance succeed.
        with (
            patch.object(Path, "replace", side_effect=OSError(errno.ENOSPC, "secret-detail")),
            self.assertLogs("privateerr", level="WARNING") as logged,
        ):
            self.assertEqual(self.supervisor.resolve_pending(), Pending.UNAVAILABLE)
            self.assertEqual(self.supervisor.resolve_pending(), Pending.UNAVAILABLE)

        self.assertEqual(len(logged.output), 1)
        self.assertIn("no space left", logged.output[0])
        self.assertIn("Cannot publish configuration", logged.output[0])
        self.assertNotIn("secret-detail", logged.output[0])
        self.assertNotIn("API connectivity", logged.output[0])
        self.assertTrue(self.store.pending.exists())
        self.assertEqual(self.store.saved_settings(), self.original)

        # Once storage is writable again, reconcile the retained update without generating anew.
        self.assertEqual(self.supervisor.resolve_pending(), Pending.RESOLVED)
        self.assertEqual(self.store.saved_settings(), self.candidate)
        self.assertFalse(self.store.pending.exists())
        self.generator.generate.assert_called_once()
        self.client.apply.assert_called_once()

    def test_region_logs_distinguish_candidate_from_confirmed_recovery(self):
        """Log the saved candidate region, never a requested region or unconfirmed success."""

        path = self.root / "candidate/privateerr.env"
        path.write_text(path.read_text().replace("PIA_REGION_ID=ca", "PIA_REGION_ID=ca_toronto"))

        with self.assertLogs("privateerr", level="INFO") as logged:
            self.supervisor.recover()

        output = "\n".join(logged.output)
        self.assertIn("candidate VPN region: ca_toronto; not yet applied", output)
        confirmation = "Gluetun is using the replacement WireGuard settings."
        self.assertNotIn(confirmation, output)
        self.assertNotIn("198.51.100", output)
        self.assertNotIn(self.candidate["wireguard"]["private_key"], output)

        # Only readback plus a healthy tunnel permits the confirmed-region message.
        self.active = self.candidate
        self.client.healthy.return_value = True

        with self.assertLogs("privateerr", level="INFO") as logged:
            self.supervisor.resolve_pending()

        output = "\n".join(logged.output)
        self.assertIn(confirmation, output)
        self.assertIn("VPN region: ca_toronto", output)

    def test_catalog_failure_during_recovery_identifies_pia_and_preserves_retry_policy(self):
        """Working control requests must not produce Gluetun advice when the PIA catalog fails."""

        saved = self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()
        self.config.marker.touch()

        for error in (
            CatalogUnavailable("request timed out"),
            CatalogUnavailable("connection failed"),
            CatalogUnavailable("HTTP response rejected", 401),
            CatalogUnavailable("HTTP response rejected", 403),
            CatalogUnavailable("invalid response"),
            CatalogUnavailable("private-catalog-detail"),
        ):
            with self.subTest(reason=error.reason, status=error.status):
                self.client.reset_mock()
                self.client.catalog.side_effect = error
                self.supervisor = Supervisor(
                    self.config, self.store, self.client, self.generator, clock=lambda: self.now
                )
                self.now = 0
                self.supervisor.step()
                self.now = self.config.failure_seconds

                with self.assertLogs("privateerr", level="WARNING") as captured:
                    self.supervisor.step()

                output = "\n".join(captured.output)
                self.assertIn("Recovery preparation failed: PIA server list", output)
                self.assertIn(error.diagnostic(), output)
                self.assertIn("check Privateerr's internet access", output)
                self.assertNotIn("Gluetun control listener", output)
                self.assertNotIn("shared Gluetun API key", output)
                self.assertNotIn("private-catalog-detail", output)
                self.assertNotIn(self.config.api_key, output)
                self.assertIn("next recovery attempt in 5 seconds", output)
                self.client.get.assert_any_call("/v1/vpn/status")
                self.client.get.assert_any_call("/v1/vpn/settings")
                self.client.catalog.assert_called_once_with()
                self.client.apply.assert_not_called()
                self.generator.generate.assert_not_called()
                self.assertTrue(self.config.marker.exists())
                self.assertEqual(self.supervisor.next_attempt, self.now + self.config.cooldown)
                self.assertEqual(self.supervisor.delay, self.config.cooldown * 2)
                self.assertEqual(
                    saved,
                    (self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()),
                )

    def test_api_warning_guidance_preserves_retries_readiness_and_pending_files(self):
        """Classify actionable warnings without changing unavailable-API recovery decisions."""

        self.store.retain(self.root / "candidate", self.store.pending)
        pending = {path: path.read_bytes() for path in self.store.pending.iterdir()}
        saved = self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()
        self.config.marker.touch()

        for error, expected in (
            (
                APIUnavailable("HTTP response rejected", 401),
                "shared Gluetun API key and allowed routes",
            ),
            (
                APIUnavailable("HTTP response rejected", 403),
                "shared Gluetun API key and allowed routes",
            ),
            (
                APIUnavailable("request timed out"),
                "Gluetun control listener and shared Docker network",
            ),
            (
                APIUnavailable("connection failed"),
                "Gluetun control listener and shared Docker network",
            ),
            (APIUnavailable("invalid response"), "check connectivity and route authorization"),
            (APIUnavailable("private-api-detail"), "check connectivity and route authorization"),
        ):
            with self.subTest(reason=error.reason, status=error.status):
                self.client.reset_mock()
                self.client.get.side_effect = error
                self.supervisor = Supervisor(
                    self.config, self.store, self.client, self.generator, clock=lambda: self.now
                )

                # Two failed observations still retry the API while suppressing identical warnings.
                with self.assertLogs("privateerr", level="WARNING") as captured:
                    self.supervisor.step()
                    self.supervisor.step()

                self.assertEqual(len(captured.output), 1)
                output = captured.output[0]
                self.assertIn("Cannot access Gluetun control API", output)
                self.assertIn(expected, output)
                self.assertIn(error.diagnostic(), output)
                self.assertNotIn("private-api-detail", output)
                self.assertNotIn(self.config.api_key, output)
                self.assertNotIn(self.original["wireguard"]["private_key"], output)
                self.assertEqual(self.client.get.call_count, 2)
                self.client.get.assert_called_with("/v1/vpn/status")
                self.client.healthy.assert_not_called()
                self.client.apply.assert_not_called()
                self.generator.generate.assert_not_called()
                self.assertTrue(self.config.marker.exists())
                self.assertEqual(self.supervisor.next_attempt, 0)
                self.assertEqual(self.supervisor.delay, self.config.cooldown)
                self.assertIsNone(self.supervisor.failed_since)
                self.assertEqual(
                    saved,
                    (self.config.config_path.read_bytes(), self.config.metadata_path.read_bytes()),
                )
                self.assertEqual(pending, {path: path.read_bytes() for path in pending})

    def test_recovery_input_error_does_not_expose_exception_values(self):
        """Give an actionable generation diagnostic without serializing a credential-bearing error."""

        with self.assertLogs("privateerr", level="WARNING") as captured:
            self.supervisor.failure(
                "Recovery preparation failed", ConfigurationError("secret-detail")
            )

        output = "\n".join(captured.output)
        self.assertIn("PIA_USER and PIA_PASS", output)
        self.assertNotIn("secret-detail", output)

    def test_one_shot_regenerates_even_with_valid_saved_pair(self):
        """Preserve legacy one-shot behavior even when a valid configuration already exists."""

        config = replace(self.config, recover=False, keepalive=False)
        Supervisor(config, self.store, self.client, self.generator).run()
        self.generator.generate.assert_called_once_with()
        self.assertEqual(self.store.saved_settings(), self.candidate)
