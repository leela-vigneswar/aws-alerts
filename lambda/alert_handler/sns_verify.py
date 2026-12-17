"""Verify Amazon SNS message signatures (SignatureVersion 1 and 2).

Pure Python (no third-party packages): reads the RSA public key from the
SNS signing certificate and checks the PKCS#1 v1.5 signature.
"""
import base64
import hashlib
import re
import urllib.parse
import urllib.request

CERT_HOST_RE = re.compile(r"^sns\.[a-z0-9-]+\.amazonaws\.com(\.cn)?$")

NOTIFICATION_KEYS = ["Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"]
CONFIRM_KEYS = ["Message", "MessageId", "SubscribeURL", "Timestamp", "Token", "TopicArn", "Type"]

# DER DigestInfo prefixes for PKCS#1 v1.5
DIGEST_INFO = {
    "sha1": bytes.fromhex("3021300906052b0e03021a05000414"),
    "sha256": bytes.fromhex("3031300d060960864801650304020105000420"),
}

_cert_cache = {}


class SnsVerifyError(Exception):
    pass


def is_valid_sns_url(url):
    """Only accept https URLs on sns.<region>.amazonaws.com."""
    try:
        parts = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(CERT_HOST_RE.match(parts.hostname or ""))


def _fetch_cert(url):
    if url in _cert_cache:
        return _cert_cache[url]
    if not is_valid_sns_url(url) or not url.endswith(".pem"):
        raise SnsVerifyError(f"untrusted SigningCertURL: {url}")
    with urllib.request.urlopen(url, timeout=5) as resp:
        pem = resp.read().decode()
    _cert_cache[url] = pem
    return pem


# ---- minimal DER reader -------------------------------------------------

def _read_tlv(data, pos):
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, pos, pos + length  # tag, value start, value end


def _children(data, start, end):
    items = []
    pos = start
    while pos < end:
        tag, vstart, vend = _read_tlv(data, pos)
        items.append((tag, vstart, vend))
        pos = vend
    return items


def rsa_public_key_from_pem(pem):
    """Return (n, e) from an X.509 certificate in PEM form."""
    body = "".join(line for line in pem.strip().splitlines() if "-----" not in line)
    der = base64.b64decode(body)
    _, cs, ce = _read_tlv(der, 0)                 # Certificate
    tbs_tag, ts, te = _children(der, cs, ce)[0]   # tbsCertificate
    fields = _children(der, ts, te)
    if fields[0][0] == 0xA0:                      # optional [0] version
        fields = fields[1:]
    # serial, signature, issuer, validity, subject, subjectPublicKeyInfo
    _, ss, se = fields[5]
    spki = _children(der, ss, se)
    _, bs, be = spki[1]                           # BIT STRING
    key = der[bs + 1:be]                          # skip "unused bits" byte
    _, ks, ke = _read_tlv(key, 0)
    (_, ns, ne), (_, es, ee) = _children(key, ks, ke)[:2]
    return int.from_bytes(key[ns:ne], "big"), int.from_bytes(key[es:ee], "big")


def rsa_verify(n, e, signature, message, hash_name):
    k = (n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    em = pow(int.from_bytes(signature, "big"), e, n).to_bytes(k, "big")
    digest = DIGEST_INFO[hash_name] + hashlib.new(hash_name, message).digest()
    pad_len = k - len(digest) - 3
    if pad_len < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * pad_len + b"\x00" + digest
    return em == expected


# ---- SNS ----------------------------------------------------------------

def string_to_sign(msg):
    keys = NOTIFICATION_KEYS if msg.get("Type") == "Notification" else CONFIRM_KEYS
    out = ""
    for key in keys:
        if key in msg and msg[key] is not None:
            out += f"{key}\n{msg[key]}\n"
    return out.encode()


def verify(msg, cert_fetcher=_fetch_cert):
    """Raise SnsVerifyError if the SNS message signature is not valid."""
    version = str(msg.get("SignatureVersion", ""))
    hash_name = {"1": "sha1", "2": "sha256"}.get(version)
    if not hash_name:
        raise SnsVerifyError(f"unsupported SignatureVersion {version!r}")
    for key in ("Signature", "SigningCertURL", "Type", "TopicArn"):
        if not msg.get(key):
            raise SnsVerifyError(f"missing {key}")
    n, e = rsa_public_key_from_pem(cert_fetcher(msg["SigningCertURL"]))
    signature = base64.b64decode(msg["Signature"])
    if not rsa_verify(n, e, signature, string_to_sign(msg), hash_name):
        raise SnsVerifyError("bad signature")
