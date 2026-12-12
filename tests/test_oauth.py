from __future__ import annotations

import json
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from qmaildesk import oauth


class PkceTests(unittest.TestCase):
    def test_rfc7636_vector(self):
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        self.assertEqual(
            oauth.pkce_challenge(verifier),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
        )

    def test_verifier_is_urlsafe(self):
        verifier = oauth.pkce_verifier()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertNotIn("=", verifier)
        self.assertNotIn("+", verifier)
        self.assertNotIn("/", verifier)

    def test_authorize_url_contains_pkce_and_state(self):
        provider = oauth.oauth_provider("google")
        url = oauth.build_authorize_url(
            provider,
            "client-123",
            "http://127.0.0.1:1234/",
            "state-xyz",
            "challenge-abc",
            login_hint="user@gmail.com",
        )
        parsed = urllib.parse.urlsplit(url)
        params = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(parsed.netloc, "accounts.google.com")
        self.assertEqual(params["client_id"], ["client-123"])
        self.assertEqual(params["redirect_uri"], ["http://127.0.0.1:1234/"])
        self.assertEqual(params["code_challenge"], ["challenge-abc"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["state"], ["state-xyz"])
        self.assertEqual(params["login_hint"], ["user@gmail.com"])
        self.assertEqual(params["access_type"], ["offline"])

    def test_microsoft_provider_uses_localhost(self):
        provider = oauth.oauth_provider("microsoft")
        self.assertEqual(provider.loopback_host, "localhost")
        self.assertIn("IMAP.AccessAsUser.All", provider.scope)


class BundleTests(unittest.TestCase):
    def test_round_trip(self):
        bundle = oauth.encode_bundle(
            "google",
            {
                "access_token": "at-1",
                "refresh_token": "rt-1",
                "expires_in": 3600,
                "scope": "mail",
            },
            "client-1",
            "secret-1",
        )
        self.assertTrue(oauth.is_oauth_bundle(bundle))
        payload = oauth.decode_bundle(bundle)
        self.assertEqual(payload["kind"], "oauth2")
        self.assertEqual(payload["provider"], "google")
        self.assertEqual(payload["access_token"], "at-1")
        self.assertEqual(payload["refresh_token"], "rt-1")
        self.assertEqual(payload["client_id"], "client-1")
        self.assertEqual(payload["client_secret"], "secret-1")
        self.assertGreater(payload["expires_at"], time.time())

    def test_plain_password_is_not_a_bundle(self):
        self.assertFalse(oauth.is_oauth_bundle("auth-code"))
        self.assertFalse(oauth.is_oauth_bundle("{not json"))
        with self.assertRaises(oauth.OAuthError):
            oauth.decode_bundle("auth-code")

    def test_needs_refresh(self):
        fresh = {"expires_at": time.time() + 3600}
        stale = {"expires_at": time.time() - 10}
        soon = {"expires_at": time.time() + 30}
        self.assertFalse(oauth.bundle_needs_refresh(fresh))
        self.assertTrue(oauth.bundle_needs_refresh(stale))
        self.assertTrue(oauth.bundle_needs_refresh(soon))
        self.assertTrue(oauth.bundle_needs_refresh({}))

    def test_token_and_bundle_uses_cached_token(self):
        bundle = oauth.encode_bundle(
            "google",
            {"access_token": "cached", "refresh_token": "rt", "expires_in": 3600},
            "client",
        )
        token, updated = oauth.token_and_bundle(bundle)
        self.assertEqual(token, "cached")
        self.assertEqual(updated, bundle)

    def test_token_and_bundle_refreshes_expired(self):
        bundle = oauth.encode_bundle(
            "google",
            {"access_token": "old", "refresh_token": "rt", "expires_in": 60},
            "client",
        )
        payload = json.loads(bundle)
        payload["expires_at"] = time.time() - 5
        expired = json.dumps(payload)
        with mock.patch.object(
            oauth,
            "refresh_access_token",
            return_value={
                "access_token": "new",
                "refresh_token": "rt-rotated",
                "expires_in": 3600,
            },
        ) as refresh:
            token, updated = oauth.token_and_bundle(expired)
        self.assertEqual(token, "new")
        refresh.assert_called_once()
        decoded = oauth.decode_bundle(updated)
        self.assertEqual(decoded["access_token"], "new")
        self.assertEqual(decoded["refresh_token"], "rt-rotated")
        self.assertEqual(decoded["client_id"], "client")

    def test_refresh_without_refresh_token_raises(self):
        bundle = oauth.encode_bundle(
            "google", {"access_token": "old", "expires_in": -1}, "client"
        )
        with self.assertRaises(oauth.OAuthError):
            oauth.refresh_access_token("google", oauth.decode_bundle(bundle))

    def test_xoauth2_string(self):
        value = oauth.xoauth2_string("user@gmail.com", "token")
        self.assertEqual(
            value,
            "user=user@gmail.com\x01auth=Bearer token\x01\x01",
        )

    def test_authenticator_answers_challenge_once(self):
        auth = oauth.XOAuth2Authenticator("user", "token")
        self.assertIn(b"user=user", auth())
        self.assertEqual(auth(b"error"), b"")
        smtp_auth = oauth.SmtpXOAuth2("user", "token")
        self.assertIn("user=user", smtp_auth())
        self.assertEqual(smtp_auth(b"error"), "")


class CallbackServerTests(unittest.TestCase):
    def test_captures_code(self):
        server = oauth.CallbackServer()
        redirect = server.start()
        try:
            self.assertTrue(redirect.startswith("http://127.0.0.1:"))
            port = urllib.parse.urlsplit(redirect).port
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/?code=abc123&state=state-1", timeout=5
            ) as response:
                body = response.read().decode("utf-8")
            self.assertIn("授权成功", body)
            code, state = server.wait(timeout=3)
            self.assertEqual(code, "abc123")
            self.assertEqual(state, "state-1")
        finally:
            server.stop()

    def test_access_denied_is_reported(self):
        server = oauth.CallbackServer()
        redirect = server.start()
        try:
            port = urllib.parse.urlsplit(redirect).port
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/?error=access_denied", timeout=5
                ).read()
            except urllib.error.HTTPError:
                pass
            with self.assertRaises(oauth.OAuthError) as caught:
                server.wait(timeout=3)
            self.assertIn("取消", str(caught.exception))
        finally:
            server.stop()

    def test_timeout(self):
        server = oauth.CallbackServer()
        server.start()
        try:
            with self.assertRaises(oauth.OAuthError):
                server.wait(timeout=1)
        finally:
            server.stop()

    def test_cancel_event_aborts_wait(self):
        server = oauth.CallbackServer()
        server.start()
        cancel = threading.Event()
        cancel.set()
        try:
            with self.assertRaises(oauth.OAuthError) as caught:
                server.wait(timeout=30, cancel=cancel)
            self.assertIn("取消", str(caught.exception))
        finally:
            server.stop()

    def test_404_for_other_paths(self):
        server = oauth.CallbackServer()
        redirect = server.start()
        try:
            port = urllib.parse.urlsplit(redirect).port
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/other?code=x", timeout=5
                ).read()
            self.assertEqual(caught.exception.code, 404)
        finally:
            server.stop()


class ExchangeTests(unittest.TestCase):
    def test_exchange_posts_code_and_verifier(self):
        provider = oauth.oauth_provider("google")
        captured = {}

        def fake_post(url, data, timeout=25.0):
            captured["url"] = url
            captured["data"] = data
            return {"access_token": "at", "refresh_token": "rt", "expires_in": 10}

        with mock.patch.object(oauth, "_post_form", side_effect=fake_post):
            tokens = oauth.exchange_code(
                provider, "cid", "secret", "code-1", "http://127.0.0.1:9/", "verifier"
            )
        self.assertEqual(tokens["access_token"], "at")
        self.assertEqual(captured["url"], provider.token_url)
        self.assertEqual(captured["data"]["grant_type"], "authorization_code")
        self.assertEqual(captured["data"]["code"], "code-1")
        self.assertEqual(captured["data"]["code_verifier"], "verifier")
        self.assertEqual(captured["data"]["client_secret"], "secret")

    def test_full_authorization_flow_with_mocked_callback(self):
        provider = oauth.oauth_provider("google")
        seen = {}

        def fake_exchange(prov, client_id, client_secret, code, redirect, verifier):
            seen.update(
                client_id=client_id,
                client_secret=client_secret,
                code=code,
                redirect=redirect,
                verifier=verifier,
            )
            return {
                "access_token": "at",
                "refresh_token": "rt",
                "expires_in": 3600,
            }

        def on_url(url: str) -> None:
            parsed = urllib.parse.urlsplit(url)
            params = urllib.parse.parse_qs(parsed.query)
            state = params["state"][0]
            redirect = params["redirect_uri"][0]
            seen["authorize_url"] = url
            try:
                urllib.request.urlopen(
                    f"{redirect}?code=the-code&state={state}", timeout=5
                ).read()
            except urllib.error.HTTPError:
                pass

        with mock.patch.object(oauth, "exchange_code", side_effect=fake_exchange):
            bundle = oauth.run_authorization(
                provider,
                "client-1",
                "secret-1",
                login_hint="user@gmail.com",
                timeout=10,
                on_url=on_url,
            )
        self.assertEqual(seen["client_id"], "client-1")
        self.assertEqual(seen["code"], "the-code")
        self.assertTrue(seen["redirect"].startswith("http://127.0.0.1:"))
        self.assertEqual(len(seen["verifier"]), len(oauth.pkce_verifier()))
        decoded = oauth.decode_bundle(bundle)
        self.assertEqual(decoded["access_token"], "at")
        self.assertEqual(decoded["provider"], "google")

    def test_authorization_requires_client_id(self):
        provider = oauth.oauth_provider("google")
        with self.assertRaises(oauth.OAuthError):
            oauth.run_authorization(provider, "", "", timeout=2)

    def test_microsoft_does_not_require_secret(self):
        provider = oauth.oauth_provider("microsoft")
        # A missing secret is fine for Microsoft public clients; the flow fails
        # later, at the network step, but not on validation.
        self.assertFalse(provider.client_secret_required)
        with self.assertRaises(oauth.OAuthError) as caught:
            oauth.run_authorization(
                provider, "client", "", timeout=1, on_url=lambda url: None
            )
        self.assertIn("超时", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
