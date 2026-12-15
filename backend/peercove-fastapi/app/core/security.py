import hmac
import http.client
import ipaddress
import json
import base64
import os
import time
import urllib.request
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from typing import Any, Optional, Tuple, List, Dict
from datetime import datetime, timezone
from fastapi import HTTPException, Security, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError
from app.core.config import settings

# Parse encryption keys
def get_encryption_keys() -> dict[str, bytes]:
    try:
        keys_dict = json.loads(settings.INTAKE_ENCRYPTION_KEYS_JSON)
        base_keys = {k: base64.b64decode(v) for k, v in keys_dict.items()}
    except Exception:
        # Fallback 32-byte key
        base_keys = {"v1": b"0" * 32}
    if "ENCRYPTION_KEYS" in globals() and isinstance(ENCRYPTION_KEYS, dict):
        base_keys.update(ENCRYPTION_KEYS)
    return base_keys

ENCRYPTION_KEYS = get_encryption_keys()
CURRENT_KEY_VERSION = settings.INTAKE_CURRENT_ENCRYPTION_KEY_VERSION

KMS_KEY_METADATA: Dict[str, dict] = {
    "v1": {
        "version": "v1",
        "algorithm": "AES-256-GCM",
        "status": "primary",
        "created_at": "2026-01-01T00:00:00Z",
    }
}

def list_kms_keys() -> list[dict]:
    results = []
    for ver in sorted(ENCRYPTION_KEYS.keys()):
        meta = KMS_KEY_METADATA.get(ver, {})
        results.append({
            "version": ver,
            "algorithm": meta.get("algorithm", "AES-256-GCM"),
            "status": "primary" if ver == CURRENT_KEY_VERSION else "active",
            "created_at": meta.get("created_at", "2026-01-01T00:00:00Z"),
        })
    return results

def rotate_kms_key() -> dict:
    global CURRENT_KEY_VERSION
    new_version_num = len(ENCRYPTION_KEYS) + 1
    new_version = f"v{new_version_num}"
    new_key = os.urandom(32)
    ENCRYPTION_KEYS[new_version] = new_key
    prev_ver = CURRENT_KEY_VERSION
    CURRENT_KEY_VERSION = new_version
    now_iso = datetime.now(timezone.utc).isoformat()
    KMS_KEY_METADATA[new_version] = {
        "version": new_version,
        "algorithm": "AES-256-GCM",
        "status": "primary",
        "created_at": now_iso,
    }
    return {
        "previousVersion": prev_ver,
        "currentVersion": new_version,
        "algorithm": "AES-256-GCM",
        "status": "rotated",
        "timestamp": now_iso,
    }

IV_LENGTH = 12
TAG_LENGTH = 16

def encrypt_content(plaintext: str) -> Tuple[bytes, str]:
    """
    Encrypts plaintext using AES-256-GCM.
    Matches Node.js format: IV (12 bytes) + AuthTag (16 bytes) + Ciphertext
    """
    key = ENCRYPTION_KEYS.get(CURRENT_KEY_VERSION)
    if not key:
        raise ValueError(f"Missing key version: {CURRENT_KEY_VERSION}")
    
    aesgcm = AESGCM(key)
    iv = os.urandom(IV_LENGTH)
    data = plaintext.encode("utf-8")
    ct_tag = aesgcm.encrypt(iv, data, None)
    
    # ct_tag has ciphertext followed by 16-byte tag
    ciphertext = ct_tag[:-TAG_LENGTH]
    tag = ct_tag[-TAG_LENGTH:]
    
    packed = iv + tag + ciphertext
    return packed, CURRENT_KEY_VERSION

def decrypt_content(packed: Optional[bytes], key_version: Optional[str]) -> Optional[str]:
    """
    Decrypts payload packed as IV (12 bytes) + AuthTag (16 bytes) + Ciphertext.
    """
    if not packed or len(packed) < IV_LENGTH + TAG_LENGTH:
        return None
    
    version = key_version or CURRENT_KEY_VERSION
    key = ENCRYPTION_KEYS.get(version)
    if not key:
        return "[Encrypted Note]"
    
    try:
        iv = packed[:IV_LENGTH]
        tag = packed[IV_LENGTH:IV_LENGTH + TAG_LENGTH]
        ciphertext = packed[IV_LENGTH + TAG_LENGTH:]
        
        aesgcm = AESGCM(key)
        decrypted = aesgcm.decrypt(iv, ciphertext + tag, None)
        return decrypted.decode("utf-8")
    except Exception:
        return "[Encrypted Content]"

# Authentication
security = HTTPBearer(auto_error=False)
_JWKS_CLIENT: Optional[PyJWKClient] = None
_JWKS_CLIENT_URL: Optional[str] = None


def is_production() -> bool:
    return (getattr(settings, "ENVIRONMENT", "development") or "").strip().lower() == "production"


def verify_internal_service_key(provided_key: Optional[str]) -> bool:
    configured = (getattr(settings, "INTERNAL_SERVICE_KEY", None) or "").strip()
    if not configured or not provided_key:
        return False
    return hmac.compare_digest(provided_key.strip(), configured)


def _is_loopback_url(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if host in ("localhost", "127.0.0.1", "::1", "[::1]"):
        return True
    stripped = host.strip("[]")
    try:
        return ipaddress.ip_address(stripped).is_loopback
    except ValueError:
        return False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        return None


class LoopbackSafePyJWKClient(PyJWKClient):
    """PyJWKClient that bypasses HTTP_PROXY/HTTPS_PROXY for loopback JWKS URLs."""

    def fetch_data(self) -> Any:
        if not _is_loopback_url(self.uri):
            return super().fetch_data()
        try:
            r = urllib.request.Request(url=self.uri, headers=self.headers)
            handlers: list[Any] = [_NoRedirectHandler(), urllib.request.ProxyHandler({})]
            if self.ssl_context is not None:
                handlers.append(urllib.request.HTTPSHandler(context=self.ssl_context))
            opener = urllib.request.build_opener(*handlers)
            with opener.open(r, timeout=self.timeout) as response:
                jwk_set = json.load(response)
        except (URLError, TimeoutError, http.client.HTTPException) as e:
            if isinstance(e, HTTPError):
                e.close()
            raise PyJWKClientConnectionError(
                f'Fail to fetch data from the url, err: "{e}"'
            ) from e

        jwk_set = self._as_jwk_set_payload(jwk_set)
        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(jwk_set)
        self._last_successful_fetch = time.monotonic()
        return jwk_set


def _get_jwks_client() -> Optional[PyJWKClient]:
    global _JWKS_CLIENT, _JWKS_CLIENT_URL
    jwks_url = (settings.AUTH_JWKS_URL or "").strip()
    if not jwks_url:
        return None
    if _JWKS_CLIENT is None or _JWKS_CLIENT_URL != jwks_url:
        try:
            _JWKS_CLIENT = LoopbackSafePyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)
            _JWKS_CLIENT_URL = jwks_url
        except Exception:
            _JWKS_CLIENT = None
            _JWKS_CLIENT_URL = None
    return _JWKS_CLIENT


def decode_verified_jwt(token: str) -> Optional[dict]:
    """
    Verifies an Ed25519 (EdDSA) JWT issued by BetterAuth / peercove-iam-py via JWKS.
    In production, fails closed (never falls back to unverified JWT decoding).
    """
    if not token or token in ("dev-jwt-token", "dev-mock-bearer-token"):
        return None

    prod = is_production()
    client = _get_jwks_client()
    if client is not None:
        try:
            signing_key = client.get_signing_key_from_jwt(token)
            decode_options: Dict[str, Any] = {
                "verify_aud": bool(settings.AUTH_AUDIENCE),
                "verify_iss": bool(settings.AUTH_ISSUER),
            }
            if prod:
                decode_options["require"] = ["exp", "sub"]
            return jwt.decode(
                token,
                signing_key.key,
                algorithms=["EdDSA", "ES256", "RS256"],
                audience=settings.AUTH_AUDIENCE,
                issuer=settings.AUTH_ISSUER,
                options=decode_options,
            )
        except Exception:
            if not prod:
                # Try signature verification without strict iss/aud in mixed localhost vs docker hostnames
                try:
                    signing_key = client.get_signing_key_from_jwt(token)
                    return jwt.decode(
                        token,
                        signing_key.key,
                        algorithms=["EdDSA", "ES256", "RS256"],
                        options={"verify_aud": False, "verify_iss": False},
                    )
                except Exception:
                    pass

    if prod:
        return None

    try:
        return jwt.decode(token, options={"verify_signature": False})
    except Exception:
        return None


async def get_current_user_id(
    request: Request = None,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security)
) -> str:
    """
    Validates Ed25519 JWT token via JWKS and returns user_id (subject claim).
    In production, fails closed with HTTP 401 when no valid verified JWT is provided.
    """
    if credentials and credentials.credentials:
        claims = decode_verified_jwt(credentials.credentials)
        if claims:
            sub = claims.get("sub") or claims.get("userId") or claims.get("id")
            if sub:
                return str(sub)
        if is_production():
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired authentication token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    if is_production():
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if request is not None:
        header_user = (
            request.headers.get("x-user-id")
            or request.headers.get("x-member-id")
            or request.headers.get("x-listener-id")
        )
        if header_user and header_user.strip():
            return header_user.strip()

    return "usr-demo-member-01"


def require_role(allowed_roles: List[str]):
    """
    FastAPI dependency enforcing RBAC role checks from verified Ed25519 JWT claims
    (or explicit role headers in non-production test seams).
    """
    async def role_checker(
        request: Request,
        credentials: Optional[HTTPAuthorizationCredentials] = Security(security)
    ) -> str:
        token_role = None
        if credentials and credentials.credentials:
            claims = decode_verified_jwt(credentials.credentials)
            if claims:
                token_role = claims.get("role") or claims.get("roles")
            elif is_production():
                raise HTTPException(
                    status_code=401,
                    detail="Invalid or expired authentication token",
                    headers={"WWW-Authenticate": "Bearer"},
                )

        if is_production():
            if not credentials or not credentials.credentials:
                raise HTTPException(
                    status_code=401,
                    detail="Authentication required",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            active_role = token_role
        else:
            req_role = request.headers.get("x-peercove-role") or request.headers.get("x-role")
            active_role = token_role or req_role

        if not active_role:
            raise HTTPException(
                status_code=403,
                detail="Access denied: Missing role authorization"
            )

        if isinstance(active_role, list):
            candidate_roles = [str(r) for r in active_role if r]
            if not candidate_roles:
                raise HTTPException(status_code=403, detail="Access denied: Missing role authorization")
            display_role = candidate_roles[0]
        else:
            candidate_roles = [str(active_role)]
            display_role = active_role if isinstance(active_role, str) else str(active_role)

        allowed_normalized = [r.lower().replace("-", "_") for r in allowed_roles]
        role_synonyms = {
            "admin": "platform_administrator",
            "supervisor": "listener_supervisor",
            "safety": "safety_operations_specialist",
        }

        if "*" in allowed_normalized or "all" in allowed_normalized or "super_admin" in allowed_normalized:
            return display_role

        for cand in candidate_roles:
            normalized = cand.lower().replace("-", "_")
            effective_role = role_synonyms.get(normalized, normalized)
            for allowed in allowed_normalized:
                if effective_role == allowed or normalized == allowed or allowed in ["*", "admin", "super_admin"]:
                    return cand if isinstance(active_role, str) else display_role
                if role_synonyms.get(allowed) == effective_role:
                    return cand if isinstance(active_role, str) else display_role

        raise HTTPException(
            status_code=403,
            detail=f"Access denied: Role '{display_role}' is not authorized. Required: {allowed_roles}"
        )
    return role_checker

