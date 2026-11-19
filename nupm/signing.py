"""Optional Ed25519 signing and a TOFU trust store (P0 supply-chain hardening).

Signing is *optional*: it requires the ``cryptography`` package. Default install
paths keep working without it, but ``--require-signature`` fails **closed** with
a clear message when crypto is unavailable.

Trust is trust-on-first-use (TOFU). A publisher name is pinned to a key id (the
short SHA-256 fingerprint of its public key) the first time we accept a valid
signature from it; a later signature presenting the *same* publisher with a
different key id is rejected. Out-of-band keys can be pinned up front (via
``nupm trust add`` or ``--publisher-key``), which turns TOFU into issuer pinning.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class SigningError(RuntimeError):
    pass


class TrustError(RuntimeError):
    pass


def crypto_available() -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: F401
        return True
    except Exception:
        return False


def _require_crypto():
    if not crypto_available():
        raise SigningError(
            "signing requires the optional 'cryptography' package "
            "(pip install 'novium-upm[signing]')")
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ed25519
    return ed25519, InvalidSignature


def canonical_json(obj: Any) -> bytes:
    """Canonical, deterministic bytes for signing/verifying a JSON object."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def key_id(public_key_b64: str) -> str:
    digest = hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()
    return "ed25519:" + digest[:16]


@dataclass
class KeyPair:
    public_key: str
    private_key: str
    key_id: str


def generate_keypair() -> KeyPair:
    ed25519, _ = _require_crypto()
    from cryptography.hazmat.primitives import serialization

    priv = ed25519.Ed25519PrivateKey.generate()
    priv_bytes = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption())
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw)
    pub_b64 = base64.b64encode(pub_bytes).decode("ascii")
    return KeyPair(public_key=pub_b64,
                   private_key=base64.b64encode(priv_bytes).decode("ascii"),
                   key_id=key_id(pub_b64))


def public_from_private(private_key_b64: str) -> str:
    ed25519, _ = _require_crypto()
    from cryptography.hazmat.primitives import serialization
    priv = ed25519.Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw)
    return base64.b64encode(pub).decode("ascii")


def sign_bytes(data: bytes, private_key_b64: str) -> str:
    ed25519, _ = _require_crypto()
    priv = ed25519.Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    return base64.b64encode(priv.sign(data)).decode("ascii")


def verify_bytes(data: bytes, signature_b64: str, public_key_b64: str) -> bool:
    ed25519, InvalidSignature = _require_crypto()
    try:
        pub = ed25519.Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        pub.verify(base64.b64decode(signature_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def sign_index(index: dict[str, Any], private_key_b64: str, publisher: str = "") -> dict[str, Any]:
    """Return a copy of ``index`` with a detached ``signature`` block."""
    body = {k: v for k, v in index.items() if k != "signature"}
    pub = public_from_private(private_key_b64)
    out = dict(index)
    out["signature"] = {
        "algo": "ed25519",
        "key_id": key_id(pub),
        "publisher": publisher,
        "public_key": pub,
        "value": sign_bytes(canonical_json(body), private_key_b64),
    }
    return out


def _check_block(signature: Any, data: bytes,
                 trust: TrustStore | None) -> tuple[bool, str]:
    if not isinstance(signature, dict):
        return False, "unsigned"
    if not crypto_available():
        return False, "cryptography not installed"
    if signature.get("algo", "ed25519") != "ed25519":
        return False, f"unsupported algo {signature.get('algo')!r}"
    pub = str(signature.get("public_key", ""))
    val = str(signature.get("value", ""))
    if not pub or not val:
        return False, "malformed signature block"
    if not verify_bytes(data, val, pub):
        return False, "signature does not verify"
    if trust is not None:
        try:
            trust.check(str(signature.get("publisher", "")),
                        str(signature.get("key_id", "")), pub)
        except TrustError as exc:
            return False, str(exc)
    return True, "ok"


def verify_index_signature(index: dict[str, Any],
                           trust: TrustStore | None = None) -> tuple[bool, str]:
    body = {k: v for k, v in index.items() if k != "signature"}
    return _check_block(index.get("signature"), canonical_json(body), trust)


def verify_package_signature(payload: bytes, signature: Any,
                             trust: TrustStore | None = None) -> tuple[bool, str]:
    return _check_block(signature, payload, trust)


class TrustStore:
    """Persistent TOFU pin store: ``{key_id: public_key}`` + ``{publisher: key_id}``."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._keys: dict[str, str] = {}
        self._publishers: dict[str, str] = {}
        self._locked = False  # explicit pins disable TOFU auto-pinning
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            # Fail closed: a corrupted trust store must never silently become
            # an empty TOFU store that re-trusts whatever key is presented.
            raise TrustError(f"could not read trust store {self.path}: {exc}") from exc
        if not isinstance(data, dict):
            raise TrustError(f"trust store {self.path} is not a JSON object")
        self._keys = dict(data.get("keys", {}))
        self._publishers = dict(data.get("publishers", {}))
        self._locked = bool(data.get("locked", False))

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8",
                                         dir=self.path.parent, delete=False) as tf:
            tf.write(json.dumps({"keys": self._keys, "publishers": self._publishers,
                                 "locked": self._locked},
                                indent=2, sort_keys=True) + "\n")
            temp_path = Path(tf.name)
        temp_path.replace(self.path)

    def pinned_key(self, publisher: str) -> str | None:
        return self._publishers.get(publisher)

    def key_for_id(self, kid: str) -> str | None:
        return self._keys.get(kid)

    def pin_key(self, public_key_b64: str) -> str:
        """Pin a raw public key by its key id (out-of-band trust).

        An explicit pin locks the store: from then on only pinned keys and
        publishers are accepted. TOFU auto-pinning is disabled so an attacker
        cannot introduce a new key by inventing a publisher name.
        """
        kid = key_id(public_key_b64)
        self._keys[kid] = public_key_b64
        self._locked = True
        self._save()
        return kid

    def pin_publisher(self, publisher: str, public_key_b64: str) -> str:
        kid = key_id(public_key_b64)
        self._keys[kid] = public_key_b64
        self._publishers[publisher] = kid
        self._locked = True
        self._save()
        return kid

    def remove_publisher(self, publisher: str) -> bool:
        existed = self._publishers.pop(publisher, None) is not None
        if existed:
            self._save()
        return existed

    def rotate_publisher(self, publisher: str, public_key_b64: str) -> tuple[str, str]:
        """Explicitly rotate a pinned publisher's key (overrides TOFU refusal).

        Returns ``(previous_key_id, new_key_id)``. Refuses to *establish* a new
        pin — the publisher must already be trusted — so rotation can never
        silently bootstrap trust for an unknown name.
        """
        if not publisher:
            raise TrustError("publisher name is required for rotation")
        previous = self._publishers.get(publisher)
        if previous is None:
            raise TrustError(
                f"publisher {publisher!r} is not pinned; use `trust add` to trust it first")
        new_kid = key_id(public_key_b64)
        self._keys[new_kid] = public_key_b64
        self._publishers[publisher] = new_kid
        self._save()
        return previous, new_kid

    def check(self, publisher: str, key_id_str: str, public_key_b64: str) -> None:
        """TOFU gate. Raises :class:`TrustError` on any inconsistency.

        Once any key/publisher has been pinned explicitly, the store is locked:
        unknown keys and publishers are refused rather than silently trusted.
        """
        actual = key_id(public_key_b64)
        if key_id_str and key_id_str != actual:
            raise TrustError("key id does not match public key")
        if self._locked:
            if self._keys.get(actual) != public_key_b64:
                raise TrustError("key is not in the locked trust store")
            if not publisher:
                raise TrustError("publisher name required by locked trust store")
            if self._publishers.get(publisher) != actual:
                raise TrustError(
                    f"publisher {publisher!r} is not pinned to this key")
            return
        pinned_pub = self._keys.get(actual)
        if pinned_pub is not None and pinned_pub != public_key_b64:
            raise TrustError("key id pins a different public key")
        if publisher:
            pinned_kid = self._publishers.get(publisher)
            if pinned_kid and pinned_kid != actual:
                raise TrustError(
                    f"publisher {publisher!r} previously used {pinned_kid}, "
                    f"now presents {actual} — refusing (key rotation?)")
            if not pinned_kid:
                self._publishers[publisher] = actual
        if pinned_pub is None:
            self._keys[actual] = public_key_b64
        self._save()

    def as_dict(self) -> dict[str, Any]:
        return {"keys": self._keys, "publishers": self._publishers}


def default_trust_store() -> TrustStore:
    override = os.environ.get("NOVIUM_TRUST_STORE", "")
    path = Path(override) if override else Path.home() / ".novium" / "trusted_keys.json"
    return TrustStore(path)
