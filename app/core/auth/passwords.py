import base64
import hashlib
import secrets

def hash_password(password):
    salt=secrets.token_bytes(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,310000)
    return 'pbkdf2_sha256$310000$'+base64.urlsafe_b64encode(salt).decode().rstrip('=')+'$'+base64.urlsafe_b64encode(digest).decode().rstrip('=')

def verify_password(password,encoded):
    try:
        scheme,iters,salt_b64,digest_b64=encoded.split('$',3)
        if scheme!='pbkdf2_sha256': return False
        salt=base64.urlsafe_b64decode(salt_b64+'===')
        expected=base64.urlsafe_b64decode(digest_b64+'===')
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,int(iters))
        return secrets.compare_digest(actual,expected)
    except Exception:
        return False
