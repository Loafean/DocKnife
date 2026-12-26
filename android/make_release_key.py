"""Make the key that signs DocKnife's Android releases. Run it once, on your own computer.

    pip install cryptography
    python android/make_release_key.py

It writes docknife-release.p12 next to your current folder (never inside the repo) and prints
the two values for the repository's Actions secrets:

    BK_KEYSTORE           the key file, base64
    BK_KEYSTORE_PASSWORD  its password

Keep the .p12 file and the password somewhere safe and offline. Android only installs an update
that is signed with the same key as the installed app: lose the key, and every phone has to
uninstall the app (and its saved rules) to get the next version.
"""

from __future__ import annotations

import base64
import datetime
import secrets
import sys
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, pkcs12
    from cryptography.x509.oid import NameOID
except ImportError:
    sys.exit("This needs the cryptography package: pip install cryptography")

ALIAS = "breadknife"


def make(password: str) -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    # A neutral name: the certificate is readable by anyone who has the APK.
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DocKnife")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365 * 50))
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        ALIAS.encode(), key, certificate, None, BestAvailableEncryption(password.encode())
    )


def main() -> None:
    target = Path("docknife-release.p12").resolve()
    if (Path.cwd() / "android" / "make_release_key.py").exists() or (Path.cwd() / ".git").exists():
        sys.exit("Run this outside the repository, so the key can't be committed by accident.")
    if target.exists():
        sys.exit(f"{target} already exists. Keep using that key; a new one can't update the installed app.")
    password = secrets.token_urlsafe(24)
    data = make(password)
    target.write_bytes(data)
    print(f"Wrote {target}. Back it up, with the password below, somewhere safe and offline.\n")
    print("Add these as Actions secrets (repository Settings > Secrets and variables > Actions):\n")
    print(f"BK_KEYSTORE_PASSWORD\n{password}\n")
    print(f"BK_KEYSTORE\n{base64.b64encode(data).decode()}")


if __name__ == "__main__":
    main()
