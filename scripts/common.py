"""Shared helpers for the data refresh scripts."""
import datetime as dt, gzip, io, json, os, re, sys, time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = {"User-Agent": "IL-district-contract-finder/1.0 (public-records lookup for union members; GitHub Pages; "
      "contact via the GitHub repository)"}

def log(*a):
    print(*a, flush=True)

def today():
    return dt.date.today().isoformat()

def load(name, default=None):
    p = DATA / name
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))

def save(name, obj, pretty=False):
    txt = json.dumps(obj, ensure_ascii=False, indent=1 if pretty else None,
                     separators=None if pretty else (",", ":"), sort_keys=pretty)
    (DATA / name).write_text(txt, encoding="utf-8")

def num(v):
    """'$12,345' -> 12345.0, '18.5%' -> 18.5; ISBE suppression marks like '*' or 'n<10' -> None."""
    if v is None: return None
    if isinstance(v, (int, float)): return round(float(v), 2)
    s = str(v).strip().replace(",", "").replace("$", "").replace("%", "")
    try: return round(float(s), 2)
    except ValueError: return None

_BUNDLES = {}

def _signed_by(cert, issuer):
    try:
        cert.verify_directly_issued_by(issuer)
        return True
    except Exception:
        return False

def ca_bundle_for(host, port=443):
    """Some sites (ilga.gov) don't send their intermediate certificate. Browsers fetch it from the
    address listed in the site's certificate (AIA); Python doesn't, so we do the same here and still
    verify the full chain against the standard trusted roots."""
    if host in _BUNDLES:
        return _BUNDLES[host]
    import ssl, tempfile, certifi
    from cryptography import x509
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
    cert = x509.load_pem_x509_certificate(ssl.get_server_certificate((host, port)).encode())
    extra = []
    for _ in range(4):
        try:
            aia = cert.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
        except x509.ExtensionNotFound:
            break
        urls = [d.access_location.value for d in aia if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS]
        if not urls:
            break
        raw = requests.get(urls[0], headers=UA, timeout=30).content
        try:
            issuer = x509.load_der_x509_certificate(raw)
        except ValueError:
            try:
                issuer = x509.load_pem_x509_certificate(raw)
            except ValueError:
                issuer = pkcs7.load_der_pkcs7_certificates(raw)[0]
        extra.append(issuer.public_bytes(Encoding.PEM).decode())
        if issuer.issuer == issuer.subject:
            break
        cert = issuer
    # Only use what we fetched if it really chains up to one of the standard trusted roots;
    # otherwise a site could vouch for itself by pointing to a certificate of its own.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        roots = x509.load_pem_x509_certificates(Path(certifi.where()).read_bytes())
    chain = [x509.load_pem_x509_certificate(p.encode()) for p in extra]
    root_fps = {r.fingerprint(hashes.SHA256()) for r in roots}
    if chain and chain[-1].issuer == chain[-1].subject:      # the site's chain ends in a root: must be a known one
        if chain[-1].fingerprint(hashes.SHA256()) not in root_fps:
            raise RuntimeError(f"{host}: certificate chain ends in an untrusted root")
        chain, extra = chain[:-1], extra[:-1]
    if chain:
        top = chain[-1]
        anchor = next((r for r in roots if r.subject == top.issuer and _signed_by(top, r)), None)
        if anchor is None:
            raise RuntimeError(f"{host}: fetched intermediate certificate does not chain to a trusted root")
        for lower, upper in zip(chain, chain[1:]):
            if not _signed_by(lower, upper):
                raise RuntimeError(f"{host}: fetched certificate chain is broken")
    fd, path = tempfile.mkstemp(suffix=".pem")
    with os.fdopen(fd, "w") as f:
        f.write(Path(certifi.where()).read_text() + "\n" + "".join(extra))
    log(f"  {host}: added {len(extra)} missing intermediate certificate(s) from the site's certificate")
    _BUNDLES[host] = path
    return path

def get(url, tries=4, **kw):
    kw.setdefault("timeout", 60)
    headers = {**UA, **kw.pop("headers", {})}
    from urllib.parse import urlsplit
    u = urlsplit(url); host, port = u.hostname, u.port or 443
    if host in _BUNDLES:
        kw["verify"] = _BUNDLES[host]
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=headers, **kw)
            if r.status_code == 429:
                time.sleep(30 * (i + 1)); continue
            r.raise_for_status()
            return r
        except requests.exceptions.SSLError as e:
            last = e
            if "verify" in kw:
                raise RuntimeError(f"secure connection to {host} failed even with its full certificate chain: {e}")
            kw["verify"] = ca_bundle_for(host, port)
        except requests.RequestException as e:
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"GET failed after {tries} tries: {url} ({last})")

