import base64
import hashlib
import hmac
import logging
import os

from flask import current_app, has_app_context

logger = logging.getLogger(__name__)

try:
    from cryptography.fernet import Fernet, InvalidToken, MultiFernet  # type: ignore

    _HAS_CRYPTOGRAPHY = True
except ImportError:  # pragma: no cover - optional dependency
    Fernet = None
    InvalidToken = Exception
    MultiFernet = None
    _HAS_CRYPTOGRAPHY = False


class TokenCryptoError(ValueError):
    """Raised when an encrypted token cannot be decrypted or verified."""


def _split_keys(raw_secret) -> list[bytes]:
    if isinstance(raw_secret, bytes):
        return [raw_secret] if raw_secret else []
    if isinstance(raw_secret, (list, tuple)):
        return [
            (p if isinstance(p, bytes) else str(p).strip().encode("utf-8"))
            for p in raw_secret
            if (p if isinstance(p, bytes) else str(p).strip())
        ]
    raw_str = str(raw_secret or "").strip()
    if not raw_str:
        return []
    parts = [p.strip() for p in raw_str.split(",") if p.strip()]
    if len(parts) > 1 and any(len(p) < 8 for p in parts):
        logger.warning(
            "TOKEN_ENCRYPTION_KEY/SECRET_KEY contains a short comma-separated segment (<8 chars); "
            "if your key contains a literal comma, avoid commas or pass a list."
        )
    return [p.encode("utf-8") for p in parts]


def _resolve_key_materials(key_material=None) -> list[bytes]:
    """Returns ordered encryption keys (first encrypts, all are tried on decrypt for rotation)."""
    if key_material is not None:
        keys = _split_keys(key_material)
        if not keys:
            raise TokenCryptoError("Ключ шифрования токенов не настроен")
        return keys

    candidates: list[bytes] = []
    if has_app_context():
        for cfg_key in ("TOKEN_ENCRYPTION_KEY", "SECRET_KEY"):
            for k in _split_keys(current_app.config.get(cfg_key)):
                if k not in candidates:
                    candidates.append(k)
    if not candidates:
        for env_key in ("TOKEN_ENCRYPTION_KEY", "SECRET_KEY"):
            for k in _split_keys(os.environ.get(env_key)):
                if k not in candidates:
                    candidates.append(k)
    if not candidates:
        raise TokenCryptoError("Ключ шифрования токенов не настроен")
    return candidates


def _resolve_key_material(key_material=None):
    return _resolve_key_materials(key_material)[0]


def _derive_keys(secret_bytes):
    enc_key = hmac.new(secret_bytes, b"casstream-token-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(secret_bytes, b"casstream-token-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _derive_fernet_key(secret_bytes: bytes) -> bytes:
    digest = hmac.new(secret_bytes, b"casstream-token-fernet-v2", hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest)


def _keystream(enc_key, nonce, length):
    blocks = []
    counter = 0
    generated = 0
    while generated < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        blocks.append(block)
        generated += len(block)
        counter += 1
    return b"".join(blocks)[:length]


def encrypt_token(plaintext, key_material=None):
    """Encrypts a token string with authenticated encryption (Encrypt-then-MAC)."""
    if plaintext is None:
        return None
    if not isinstance(plaintext, str) or not plaintext:
        raise TokenCryptoError("Токен для шифрования не может быть пустым")

    secret_bytes = _resolve_key_material(key_material)
    enc_key, mac_key = _derive_keys(secret_bytes)
    nonce = os.urandom(16)
    raw = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(raw))
    ciphertext = bytes(a ^ b for a, b in zip(raw, stream))
    mac = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    payload = base64.urlsafe_b64encode(nonce + ciphertext + mac).decode("ascii")
    return f"v1${payload}"


def encrypt_token_fernet(plaintext, key_material=None):
    """Encrypts a token with standard AES-128-CBC + HMAC-SHA256 Fernet (v2$) when `cryptography` is installed."""
    if not _HAS_CRYPTOGRAPHY:
        return encrypt_token(plaintext, key_material=key_material)
    if plaintext is None:
        return None
    if not isinstance(plaintext, str) or not plaintext:
        raise TokenCryptoError("Токен для шифрования не может быть пустым")
    secret_bytes = _resolve_key_material(key_material)
    token = Fernet(_derive_fernet_key(secret_bytes)).encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"v2${token}"


def decrypt_token(token_enc, key_material=None):
    """Verifies and decrypts a token encrypted by encrypt_token (v1$) or encrypt_token_fernet (v2$)."""
    if token_enc is None:
        return None
    if not isinstance(token_enc, str):
        raise TokenCryptoError("Неверный формат зашифрованного токена")

    if token_enc.startswith("v2$"):
        if not _HAS_CRYPTOGRAPHY:
            raise TokenCryptoError("Для расшифровки v2-токенов требуется пакет cryptography")
        key_materials = _resolve_key_materials(key_material)
        fernets = [Fernet(_derive_fernet_key(k)) for k in key_materials]
        try:
            raw = MultiFernet(fernets).decrypt(token_enc[3:].encode("ascii"))
            return raw.decode("utf-8")
        except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
            raise TokenCryptoError("Не удалось проверить подпись токена") from exc

    if not token_enc.startswith("v1$"):
        raise TokenCryptoError("Неверный формат зашифрованного токена")

    try:
        raw_payload = base64.urlsafe_b64decode(token_enc[3:].encode("ascii"))
    except Exception as exc:
        raise TokenCryptoError("Повреждённое кодирование токена") from exc

    if len(raw_payload) < 16 + 32 + 1:
        raise TokenCryptoError("Некорректная длина зашифрованного токена")

    nonce = raw_payload[:16]
    mac = raw_payload[-32:]
    ciphertext = raw_payload[16:-32]

    key_materials = _resolve_key_materials(key_material)
    matched_enc_key = None
    for secret_bytes in key_materials:
        enc_key, mac_key = _derive_keys(secret_bytes)
        expected_mac = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
        if hmac.compare_digest(expected_mac, mac):
            matched_enc_key = enc_key
            break

    if matched_enc_key is None:
        raise TokenCryptoError("Не удалось проверить подпись токена")

    stream = _keystream(matched_enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TokenCryptoError("Ошибка декодирования расшифрованного токена") from exc
