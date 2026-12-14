from hashlib import scrypt
import secrets
from threading import BoundedSemaphore

# Limit concurrent password work irrespective of the request thread pool size.
_workers = BoundedSemaphore(2)
_dummy_salt = bytes(16)


def _derive(password: str, salt: bytes) -> bytes:
    with _workers:
        return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt$32768$8$3${salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if stored is None:
        _derive(password, _dummy_salt)
        return False
    scheme, n, r, p, salt, digest = stored.split("$")
    if (scheme, n, r, p) != ("scrypt", "32768", "8", "3"):
        return False
    return secrets.compare_digest(_derive(password, bytes.fromhex(salt)), bytes.fromhex(digest))
