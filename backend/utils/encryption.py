import json
import base64
import os
from typing import Dict, List

import sentry_sdk
from cryptography.fernet import Fernet, InvalidToken

from api.config import settings


def _get_encryption_key() -> bytes:
    return settings.DB_ENCRYPTION_KEY.encode()


def _get_encryption_keys() -> List[bytes]:
    """Current key first, then any legacy keys from `DB_ENCRYPTION_KEY_LEGACY`
    (comma-separated, most recent first).

    B-L7: rotating DB_ENCRYPTION_KEY used to break every stored config and
    audit snapshot (InvalidToken). Reads now try the current key and then the
    legacy keys; values written after rotation use the current key only, so
    data is re-encrypted lazily on the next write.
    """
    keys = [_get_encryption_key()]
    legacy = os.getenv("DB_ENCRYPTION_KEY_LEGACY", "")
    if legacy:
        for raw in legacy.split(","):
            raw = raw.strip()
            if raw:
                keys.append(raw.encode())
    return keys

def validate_encryption_key() -> None:
    raw = settings.DB_ENCRYPTION_KEY
    
    if not raw:
        raise ValueError(
            "DB_ENCRYPTION_KEY is not set. "
            "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )

    try:
        decoded = base64.urlsafe_b64decode(raw.encode())
    except Exception:
        raise ValueError(
            "DB_ENCRYPTION_KEY is not valid URL-safe base64. "
            "Generate a correct key with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )

    if len(decoded) != 32:
        raise ValueError(
            f"DB_ENCRYPTION_KEY decodes to {len(decoded)} bytes — Fernet requires exactly 32. "
            "Generate a correct key with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )

    # Round-trip test: encrypt and decrypt a small payload to confirm the key works end-to-end
    try:
        f = Fernet(raw.encode())
        token = f.encrypt(b"sfa-key-check")
        result = f.decrypt(token)
        if result != b"sfa-key-check":
            raise ValueError("Round-trip encrypt/decrypt produced unexpected output.")
    except InvalidToken:
        raise ValueError("DB_ENCRYPTION_KEY failed the round-trip test (InvalidToken). The key may be corrupted.")
    except Exception as e:
        raise ValueError(f"DB_ENCRYPTION_KEY validation failed: {e}")

def encrypt_config(config: Dict) -> str:
    key = _get_encryption_key()
    f = Fernet(key)
    json_data = json.dumps(config)
    return f.encrypt(json_data.encode()).decode()

def decrypt_config(encrypted_data: str) -> Dict:
    if not encrypted_data:
        return {}

    for key in _get_encryption_keys():
        try:
            f = Fernet(key)
            decrypted_bytes = f.decrypt(encrypted_data.encode())
            return json.loads(decrypted_bytes.decode())
        except InvalidToken:
            continue
        except Exception as e:
            sentry_sdk.capture_exception(e)
            continue
    sentry_sdk.capture_exception(InvalidToken("Could not decrypt with any configured key (current or legacy)."))
    raise InvalidToken("Could not decrypt with any configured key (current or legacy).")

def encrypt_secret(value: str) -> str:
    return encrypt_config({"v": value})

def decrypt_secret(encrypted_data: str) -> str:
    if not encrypted_data:
        return ""
    try:
        data = decrypt_config(encrypted_data)
    except Exception:
        return encrypted_data
    return data.get("v", "") if isinstance(data, dict) else ""

def decrypt_local_llm_config(config: Dict) -> Dict:
    if not isinstance(config, dict) or not config.get("api_key"):
        return config
    decrypted = dict(config)
    decrypted["api_key"] = decrypt_secret(config["api_key"])
    return decrypted