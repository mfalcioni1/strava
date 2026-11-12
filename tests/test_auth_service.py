"""Tests for token handling in StravaAuthService (no network)."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from dotenv import dotenv_values

from strava_data.auth_service import StravaAuthService


class AuthServiceTests(unittest.TestCase):
    def _service(self, td: str, expires_at: int) -> tuple[StravaAuthService, Path]:
        env_path = Path(td) / ".env"
        env_path.write_text(
            "STRAVA_CLIENT_ID=123\n"
            "STRAVA_CLIENT_SECRET=secret\n"
            "STRAVA_ACCESS_TOKEN=access-1\n"
            "STRAVA_REFRESH_TOKEN=refresh-1\n"
            f"STRAVA_EXPIRES_AT={expires_at}\n",
            encoding="utf-8",
        )
        return StravaAuthService(str(env_path)), env_path

    def test_valid_token_configures_refresh_without_warning(self) -> None:
        expires_at = int(time.time()) + 3600
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {}, clear=True):
            svc, _ = self._service(td, expires_at)
            client = svc.ensure_token_valid()
            self.assertEqual(client.access_token, "access-1")
            self.assertEqual(client.refresh_token, "refresh-1")
            self.assertEqual(client.token_expires, expires_at)
            with self.assertNoLogs(level="WARNING"):
                client.protocol.refresh_expired_token()

    def test_save_tokens_persists_auto_refreshed_values(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {}, clear=True):
            svc, env_path = self._service(td, int(time.time()) + 3600)
            client = svc.ensure_token_valid()
            client.access_token = "access-2"
            client.refresh_token = "refresh-2"
            client.token_expires = 1999999999
            svc.save_tokens()
            saved = dotenv_values(env_path)
            self.assertEqual(saved["STRAVA_ACCESS_TOKEN"], "access-2")
            self.assertEqual(saved["STRAVA_REFRESH_TOKEN"], "refresh-2")
            self.assertEqual(saved["STRAVA_EXPIRES_AT"], "1999999999")
            self.assertEqual(saved["STRAVA_CLIENT_SECRET"], "secret")

    def test_has_refresh_token_ignores_an_unrelated_ambient_token(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
            os.environ, {"STRAVA_REFRESH_TOKEN": "ambient"}, clear=True
        ):
            env_path = Path(td) / ".env"
            env_path.write_text(
                "STRAVA_CLIENT_ID=123\nSTRAVA_CLIENT_SECRET=secret\n",
                encoding="utf-8",
            )
            svc = StravaAuthService(str(env_path))
            self.assertFalse(svc.has_refresh_token())

    def test_build_authorization_url_uses_the_local_callback(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {}, clear=True):
            svc, _ = self._service(td, int(time.time()) + 3600)
            with mock.patch.object(
                svc.client, "authorization_url", return_value="https://example.test/auth"
            ) as authorization_url:
                self.assertEqual(svc.build_authorization_url(), "https://example.test/auth")
            self.assertEqual(
                authorization_url.call_args.kwargs["redirect_uri"],
                "http://127.0.0.1:5000/authorization",
            )
            self.assertIn("activity:read_all", authorization_url.call_args.kwargs["scope"])
            self.assertEqual(authorization_url.call_args.kwargs["client_id"], 123)

    def test_exchange_authorization_code_saves_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {}, clear=True):
            svc, env_path = self._service(td, int(time.time()) + 3600)
            with mock.patch.object(
                svc.client,
                "exchange_code_for_token",
                return_value={
                    "access_token": "access-new",
                    "refresh_token": "refresh-new",
                    "expires_at": 123456,
                },
            ):
                svc.exchange_authorization_code("code-from-strava")
            saved = dotenv_values(env_path)
            self.assertEqual(saved["STRAVA_ACCESS_TOKEN"], "access-new")
            self.assertEqual(saved["STRAVA_REFRESH_TOKEN"], "refresh-new")
            self.assertEqual(saved["STRAVA_EXPIRES_AT"], "123456")


if __name__ == "__main__":
    unittest.main()
