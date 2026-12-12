from pathlib import Path
from datetime import datetime, timedelta, timezone
import ipaddress
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

p = Path('tls_lab'); p.mkdir(exist_ok=True)
if any(p.glob('*.pem')):
    raise SystemExit('TLS files already exist; reuse them rather than overwriting.')
now = datetime.now(timezone.utc)
def name(s): return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,s)])
def key(): return rsa.generate_private_key(public_exponent=65537,key_size=2048)
def builder(subject, issuer, k):
    return x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(k.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=30))
ca=key(); cn=name('Role C local upstream CA')
cert=builder(cn,cn,ca).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),critical=True).add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()),critical=False).add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()),critical=False).sign(ca,hashes.SHA256())
k=key(); leaf=builder(name('127.0.0.1'),cn,k).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False).add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False).add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()),critical=False).add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()),critical=False).add_extension(x509.KeyUsage(True,False,True,False,False,False,False,False,False),critical=True).sign(ca,hashes.SHA256())
(p/'upstream_ca.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(p/'server_cert.pem').write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
(p/'server_key.pem').write_bytes(k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
print('Generated local TLS certificates in tls_lab; CA private key was not saved.')
