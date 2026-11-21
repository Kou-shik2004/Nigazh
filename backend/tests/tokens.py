"""Real signed session tokens for the tests (low-level 8): the test key's public half is the test
settings' Clerk key, so every token goes through the real check."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def _key_pair() -> tuple[rsa.RSAPrivateKey, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return key, public.decode()


# One pair per test process: making an RSA key takes tens of milliseconds.
SIGNING_KEY, PUBLIC_PEM = _key_pair()
# Another Clerk instance's key: its tokens must never pass.
OTHER_KEY, _ = _key_pair()

# Shaped like a Clerk development instance and our local origin (3.22).
ISSUER = "https://concert-test.clerk.accounts.dev"
PARTY = "http://localhost:5173"
USER_ID = "user_29w83sxmDNGwOuEthce5gg56FcC"


def claims(sub: str = USER_ID, **extra: Any) -> dict[str, Any]:
    """A Clerk session token's claims (v2), valid for 60 s from now like Clerk's own."""
    now = int(time.time())
    return {
        "sub": sub,
        "sid": "sess_2abc",
        "iss": ISSUER,
        "azp": PARTY,
        "iat": now,
        "nbf": now,
        "exp": now + 60,
        "v": 2,
    } | extra


def sign_token(sub: str = USER_ID, *, key: rsa.RSAPrivateKey = SIGNING_KEY, **extra: Any) -> str:
    """An RS256 token; a claim set to None is left out."""
    payload = {name: value for name, value in claims(sub, **extra).items() if value is not None}
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "ins_test"})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unsigned_token(header: dict[str, Any], payload: dict[str, Any], secret: bytes = b"") -> str:
    """A token PyJWT refuses to make: `alg: none`, or HS256 keyed with the public key (C1)."""
    head = _b64(json.dumps(header).encode())
    body = _b64(json.dumps(payload).encode())
    signing_input = f"{head}.{body}".encode()
    if header["alg"] == "none":
        return f"{head}.{body}."
    signature = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(signature)}"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
