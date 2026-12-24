"""Generated keys, nested values and URLs against redact.

The table-driven cases are in test_secret_leakage.py. A failing case says how
to repeat it (see _properties.py). Assertions here use fixed messages, because
a message that shows a compared value would print the generated secret. URLs
embedded in longer text and secrets in URL path segments are not covered:
redact does not promise to remove those.
"""

from __future__ import annotations

import copy
import random
import string
import sys
import traceback
import unittest
import unittest.mock as mock
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote_plus

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _properties import SEED_VARIABLE, check_property

from agent_platform.inventory import REDACTED, SENSITIVE_KEY_TOKENS, redact

CASES = 300
# Starts and ends every fake secret, so a leaked part is found as well. No
# other generated text contains it.
MARKER = "zqjx"
SECRET_CHARACTERS = string.ascii_letters + string.digits + "-._~!$&'()*+,;=:@/?#[]% "
# Characters that may stay unencoded at each place in a URL.
USERINFO_SAFE = "!$&'()*+,;=:"
PARAMETER_SAFE = "!$'()*,;:@/?="
SEPARATORS = ("", "", "", "_", "-", ".")
WORDS = ("", "x", "my", "old", "id", "value", "2", "count", "tokens", "status", "configured", "present")
PLAIN_KEYS = ("name", "label", "path", "items", "job_count", "monkey", "public_key_id", "status", 7)
NUMERIC_SUFFIXES = ("count", "tokens")
STATUS_SUFFIXES = ("status", "configured", "present")
HOSTS = ("host", "Example.invalid", "127.0.0.1", "[::1]", "[2001:DB8::1]", "[fe80::1%25en0]", "[v1.abc]")
PORTS = ("", "", ":", ":0", ":80", ":65535", ":65536", ":99999", ":abc", ":-1", ":80:90")
SCHEMES = ("http", "https", "wss", "ssh", "git+ssh", "file", "postgresql", "HTTPS")
# Pieces of malformed URLs and awkward text.
FRAGMENTS = (
    *("://", ":", "/", "//", "@", "?", "#", "&", "=", ";", "+", "%", "%2", "%3A", "%ff", "[", "]", "::1", "v1.a"),
    *("http", "file", "a", "token", "80", "99999", " ", "\t", "\n", "\0", "\\", "~", "\u00e9", "\u0130", "\u2100", "\ud800"),
)


def fake_secret(rng: random.Random) -> str:
    return MARKER + "".join(rng.choices(SECRET_CHARACTERS, k=rng.randint(0, 24))) + MARKER


def random_case(rng: random.Random, text: str) -> str:
    return "".join(rng.choice((character.lower(), character.upper())) for character in text)


def sensitive_word(rng: random.Random) -> str:
    """A sensitive token in random case, half the time with separators between its letters."""
    token = random_case(rng, rng.choice(SENSITIVE_KEY_TOKENS))
    if rng.random() < 0.5:
        return token
    return token[0] + "".join(rng.choice(SEPARATORS) + character for character in token[1:])


def sensitive_key(rng: random.Random) -> str:
    prefix, suffix = (random_case(rng, rng.choice(WORDS)) for _ in range(2))
    return prefix + rng.choice(SEPARATORS) + sensitive_word(rng) + rng.choice(SEPARATORS) + suffix


def nest(rng: random.Random, value: Any) -> Any:
    """Put value at a random depth of dicts, lists and tuples."""
    for _ in range(rng.randint(0, 5)):
        kind = rng.randrange(3)
        if kind == 0:
            value = {"before": 1, rng.choice(PLAIN_KEYS): value}
        elif kind == 1:
            value = ["before", value]
        else:
            value = (value, None)
    return value


def parameters(rng: random.Random, secret: str | None) -> str:
    """Parameters joined with "&", with secret as the value of a sensitive one."""
    pairs = [f"{rng.choice(('view', 'page', 'q'))}={rng.choice(('', '1', 'a%20b', 'a+b'))}" for _ in range(rng.randint(0, 3))]
    if secret is not None:
        name = sensitive_key(rng)
        if rng.random() < 0.3:
            name = "".join(f"%{ord(character):02x}" if rng.random() < 0.5 else character for character in name)
        value = quote(secret, safe=rng.choice(("", PARAMETER_SAFE)))
        pairs.insert(rng.randint(0, len(pairs)), f"{name}={value}")
    return "&".join(pairs)


def secret_url(rng: random.Random) -> str:
    """A whole URL with a secret in its userinfo, query or fragment, or in several."""
    places = rng.sample(("userinfo", "query", "fragment"), k=rng.randint(1, 3))
    secret = fake_secret(rng)
    userinfo = ""
    if "userinfo" in places:
        encoded = quote(secret, safe=rng.choice(("", USERINFO_SAFE)))
        userinfo = rng.choice((f"user:{encoded}@", f"{encoded}@", f"{encoded}:x@", f":{encoded}@"))
    query = parameters(rng, secret if "query" in places else None)
    fragment = parameters(rng, secret) if "fragment" in places else rng.choice(("", "section", "view=1"))
    url = f"{rng.choice(SCHEMES)}://{userinfo}{rng.choice(HOSTS)}{rng.choice(PORTS)}{rng.choice(('', '/', '/a/b'))}"
    return url + (f"?{query}" if query else "") + (f"#{fragment}" if fragment else "")


def text_value(rng: random.Random) -> str:
    kind = rng.randrange(4)
    if kind == 0:
        return secret_url(rng)
    if kind == 1:
        return fake_secret(rng)
    pieces = "".join(rng.choices(FRAGMENTS, k=rng.randint(0, 9)))
    return pieces if kind == 2 else f"{rng.choice(('http', 'file', 'x', ''))}://{pieces}"


def any_value(rng: random.Random, depth: int = 0) -> Any:
    kind = rng.randrange(8 if depth < 4 else 5)
    if kind < 3:
        return text_value(rng)
    if kind == 3:
        return rng.choice((None, True, False))
    if kind == 4:
        return rng.choice((rng.randint(-(10**12), 10**12), rng.uniform(-1e6, 1e6)))
    if kind == 5:
        keys = [sensitive_key(rng) if rng.random() < 0.4 else rng.choice(PLAIN_KEYS) for _ in range(rng.randint(0, 4))]
        return {key: any_value(rng, depth + 1) for key in keys}
    items = [any_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    return items if kind == 6 else tuple(items)


def leaks(value: Any) -> bool:
    return MARKER in unquote_plus(repr(value)).lower()


class RedactionPropertyTests(unittest.TestCase):
    def redacted(self, value: Any) -> Any:
        try:
            return redact(value)
        except Exception as error:
            # Only the type: the exception text may hold the secret.
            kind = type(error).__name__
        self.fail(f"redact raised {kind}")

    def test_sensitive_keys_never_keep_a_string(self) -> None:
        def check(rng: random.Random) -> None:
            key = sensitive_key(rng)
            text = rng.choice((fake_secret(rng), secret_url(rng), "clean", ""))
            value = rng.choice((text, [text], (text, 1), {"inner": text}, {"count": [text]}))
            state = rng.getstate()
            result = self.redacted(nest(rng, {key: value}))
            # The same nesting around the expected result.
            rng.setstate(state)
            self.assertTrue(result == nest(rng, {key: REDACTED}), "a value under a sensitive key was not replaced")
            self.assertFalse(leaks(result), "a secret under a sensitive key survived")

        check_property(self, "redact-sensitive-keys", CASES, check)

    def test_only_the_exact_audit_status_is_kept(self) -> None:
        def check(rng: random.Random) -> None:
            document = nest(rng, {"secrets_audit_status": "clean"})
            self.assertTrue(self.redacted(document) == document, "the allowlisted audit status was changed")
            key = rng.choice(("secrets_audit_status", random_case(rng, "secrets_audit_status")))
            values = ["Clean", "clean ", " clean", "", fake_secret(rng)]
            if key != "secrets_audit_status":
                values.append("clean")
            self.assertTrue(self.redacted({key: rng.choice(values)}) == {key: REDACTED}, "a variant of the audit status was kept")

        check_property(self, "redact-audit-status", CASES, check)

    def test_url_secrets_never_survive(self) -> None:
        def check(rng: random.Random) -> None:
            url = secret_url(rng)
            self.assertTrue(leaks(url), "the generated URL holds no secret")
            self.assertFalse(leaks(self.redacted(nest(rng, url))), "a secret in a URL survived")

        check_property(self, "redact-url-secrets", CASES, check)

    def test_redact_is_total_pure_and_idempotent(self) -> None:
        def check(rng: random.Random) -> None:
            value = any_value(rng)
            before = copy.deepcopy(value)
            once = self.redacted(value)
            # repr also tells 1 from True and 1.0, and shows the key order.
            self.assertTrue(repr(value) == repr(before), "redact changed its input")
            self.assertTrue(repr(self.redacted(once)) == repr(once), "a second redact gave a different result")

        check_property(self, "redact-any-value", CASES * 5, check)

    def test_documented_metadata_is_kept(self) -> None:
        def check(rng: random.Random) -> None:
            value: int | float | None
            if rng.random() < 0.5:
                suffix = rng.choice(NUMERIC_SUFFIXES)
                value = rng.choice((0, rng.randint(-(10**9), 10**9), rng.uniform(-1e6, 1e6)))
            else:
                suffix = rng.choice(STATUS_SUFFIXES)
                value = rng.choice((True, False, None))
            # Without a separator, the suffix must follow the sensitive word.
            middle = rng.choice(("", "_", "-", ".", "_old_", "-x.", ".2-"))
            key = rng.choice(("", "my_", "X-")) + sensitive_word(rng) + middle + random_case(rng, suffix)
            document = nest(rng, {key: value})
            self.assertTrue(repr(self.redacted(document)) == repr(document), "documented metadata was changed")

        check_property(self, "redact-metadata", CASES, check)

    def test_failures_name_the_case_without_the_secret(self) -> None:
        """Control: each property fails on a broken redact, and never prints the value."""

        def unchanged(value: Any) -> Any:
            return value

        def raising(value: Any) -> Any:
            raise ValueError(f"cannot redact {value!r}")

        def growing(value: Any) -> Any:
            return [value]

        controls: tuple[tuple[Callable[[], None], Callable[[Any], Any]], ...] = (
            (self.test_sensitive_keys_never_keep_a_string, unchanged),
            (self.test_only_the_exact_audit_status_is_kept, unchanged),
            (self.test_url_secrets_never_survive, unchanged),
            (self.test_url_secrets_never_survive, raising),
            (self.test_redact_is_total_pure_and_idempotent, raising),
            (self.test_redact_is_total_pure_and_idempotent, growing),
            (self.test_documented_metadata_is_kept, growing),
        )
        for run, broken in controls:
            with self.subTest(property=run.__name__, broken=broken.__name__):
                with mock.patch.object(sys.modules[__name__], "redact", broken):
                    with self.assertRaises(AssertionError) as caught:
                        run()
                report = "".join(traceback.format_exception(caught.exception))
                self.assertFalse(leaks(report), "the failure report holds the secret")
                self.assertTrue("Property case failed: seed=" in report, "the failure report has no seed")
                self.assertTrue(SEED_VARIABLE in report, "the failure report has no rerun command")


if __name__ == "__main__":
    unittest.main()
