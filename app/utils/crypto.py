import base64
import hashlib
import hmac
import os

from flask import current_app, has_app_context


class TokenCryptoError(ValueError):
    """Raised when an encrypted token cannot be decrypted or verified."""


def _resolve_key_material(key_material=None):
    if key_material:
        return key_material.encode("utf-8") if isinstance(key_material, str) else key_material
    if has_app_context():
        secret = (
            current_app.config.get("TOKEN_ENCRYPTION_KEY")
            or current_app.config.get("SECRET_KEY")
            or ""
        )
        if secret:
            return secret.encode("utf-8")
    env_secret = os.environ.get("TOKEN_ENCRYPTION_KEY") or os.environ.get("SECRET_KEY") or ""
    if not env_secret:
        raise TokenCryptoError("Ключ шифрования токенов не настроен")
    return env_secret.encode("utf-8")


def _derive_keys(secret_bytes):
    enc_key = hmac.new(secret_bytes, b"casstream-token-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(secret_bytes, b"casstream-token-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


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


def decrypt_token(token_enc, key_material=None):
    """Verifies and decrypts a token encrypted by encrypt_token."""
    if token_enc is None:
        return None
    if not isinstance(token_enc, str) or not token_enc.startswith("v1$"):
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

    secret_bytes = _resolve_key_material(key_material)
    enc_key, mac_key = _derive_keys(secret_bytes)
    expected_mac = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_mac, mac):
        raise TokenCryptoError("Не удалось проверить подпись токена")

    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TokenCryptoError("Ошибка декодирования расшифрованного токена") from exc
