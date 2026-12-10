import hashlib
import hmac
import secrets

SCRYPT = {'n': 2**14, 'r': 8, 'p': 1, 'dklen': 32}
UNLOCK_TTL = 15 * 60
PIN_LENGTH = 4


def is_valid_pin(pin: str) -> bool:
    return len(pin) == PIN_LENGTH and pin.isdigit()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return f'scrypt${salt.hex()}${digest.hex()}'


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, salt_hex, digest_hex = stored.split('$')
    except ValueError:
        return False
    if algo != 'scrypt':
        return False
    calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **SCRYPT)
    return hmac.compare_digest(calc.hex(), digest_hex)
