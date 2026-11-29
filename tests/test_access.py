"""Access JWT の検証(署名は偽の検証器で、構造・期限・aud・iss・alg の扱いを確かめる)。"""
import asyncio
import base64
import json

from sidekick.access import AccessError, verify_access_jwt

ISS, AUD = "https://team.cloudflareaccess.com", "aud123"


def b64(o):
    return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()


def tok(claims=None, header=None, sig=b"sig"):
    c = {"exp": 2000, "aud": [AUD], "iss": ISS, "email": "a@example.com", **(claims or {})}
    h = {"alg": "RS256", "kid": "k1", **(header or {})}
    return f"{b64(h)}.{b64(c)}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode()}"


async def jwks(force):
    return {"keys": [{"kid": "k1", "kty": "RSA"}]}


async def ok_verify(jwk, sig, data):
    return sig == b"sig"


def run(token, **kw):
    return asyncio.run(verify_access_jwt(token, aud=AUD, issuer=ISS, jwks_get=jwks, rsa_verify=ok_verify, now=1000, **kw))


def rejects(token, why, **kw):
    try:
        run(token, **kw)
    except AccessError as e:
        assert str(e) == why, (str(e), why)
        return
    raise AssertionError(f"通ってしまった: {why}")


def test_valid():
    assert run(tok())["email"] == "a@example.com"


def test_rejects():
    rejects("abc", "malformed")
    rejects(tok(header={"alg": "none"}), "alg")
    rejects(tok(header={"alg": "HS256"}), "alg")
    rejects(tok(header={"kid": "other"}), "kid")
    rejects(tok(sig=b"bad"), "signature")
    rejects(tok({"exp": 900}), "expired")
    rejects(tok({"nbf": 5000}), "not-yet")
    rejects(tok({"aud": ["other"]}), "aud")
    rejects(tok({"aud": "other"}), "aud")
    rejects(tok({"iss": "https://evil.example"}), "iss")
    rejects(tok({"email": "", "sub": ""}), "subject")
    rejects(tok({"exp": "x"}), "expired")


def test_aud_string_ok_and_key_rotation():
    assert run(tok({"aud": AUD}))["aud"] == AUD
    calls = []

    async def rotating(force):
        calls.append(force)
        return {"keys": [{"kid": "k1"}]} if force else {"keys": []}

    r = asyncio.run(verify_access_jwt(tok(), aud=AUD, issuer=ISS, jwks_get=rotating, rsa_verify=ok_verify, now=1000))
    assert r["email"] and calls == [False, True]


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
