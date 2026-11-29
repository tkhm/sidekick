"""Cloudflare Access の JWT(`Cf-Access-Jwt-Assertion`)の検証。

Worker に Static Assets を付けると、Access の `ctx.access` が渡らないので、JWT を自前で検証する。
署名の検証(RS256)と、公開鍵(JWKS)の取得は、外から渡す(Workers では WebCrypto と fetch、テストでは偽物)。
ここでは、構造・署名・期限・宛先(aud)・発行元(iss)を確かめる。1つでも合わなければ、AccessError。
"""

from __future__ import annotations

import base64
import json
import time
from typing import Awaitable, Callable


class AccessError(Exception):
    pass


def b64url(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


async def verify_access_jwt(
    token: str,
    *,
    aud: str,
    issuer: str,
    jwks_get: Callable[[bool], Awaitable[dict]],  # (強制再取得するか) → {"keys": [...]}
    rsa_verify: Callable[[dict, bytes, bytes], Awaitable[bool]],  # (jwk, 署名, 署名対象) → 正しいか
    now: float | None = None,
    leeway: int = 30,
) -> dict:
    try:
        h64, p64, s64 = token.split(".")
        header, claims, sig = json.loads(b64url(h64)), json.loads(b64url(p64)), b64url(s64)
    except Exception:
        raise AccessError("malformed")
    if header.get("alg") != "RS256":  # alg の差し替え(none など)を、受け付けない
        raise AccessError("alg")
    kid = header.get("kid")

    async def find(force: bool):
        return next((k for k in (await jwks_get(force)).get("keys", []) if k.get("kid") == kid), None)

    jwk = await find(False) or await find(True)  # 鍵が入れ替わった直後は、取り直す
    if jwk is None:
        raise AccessError("kid")
    if not await rsa_verify(jwk, sig, f"{h64}.{p64}".encode()):
        raise AccessError("signature")
    t = time.time() if now is None else now
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or t > exp + leeway:
        raise AccessError("expired")
    nbf = claims.get("nbf")
    if isinstance(nbf, (int, float)) and t < nbf - leeway:
        raise AccessError("not-yet")
    claim_aud = claims.get("aud")
    if aud not in ([claim_aud] if isinstance(claim_aud, str) else claim_aud or []):
        raise AccessError("aud")
    if claims.get("iss") != issuer:
        raise AccessError("iss")
    if not (claims.get("email") or claims.get("sub")):
        raise AccessError("subject")
    return claims
