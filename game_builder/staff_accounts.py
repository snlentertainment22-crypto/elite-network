"""Persistent staff password verifiers. Manage only from the private Render shell."""
import argparse, getpass, hashlib, hmac, json, os, re, secrets, tempfile
from pathlib import Path

NAME=re.compile(r'[a-z0-9][a-z0-9_.-]{1,31}\Z')
def path():return Path(os.environ['ELITE_BUILDER_PRIVATE_ROOT'])/'staff_accounts_v1.json'
def load():
    p=path()
    if p.is_symlink():raise ValueError('Unsafe account file')
    if not p.exists():return None
    if not p.is_file() or p.stat().st_size>65536:raise ValueError('Invalid account file')
    data=json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or len(data)>64:raise ValueError('Invalid account file')
    return data

def derive(password,salt):return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1,dklen=32,maxmem=64*1024**2).hex()
def verify(accounts,name,password):
    if not isinstance(name,str) or not isinstance(password,str) or len(password)>256:return False
    record=accounts.get(name)
    salt=record['salt'] if record else '00'*16
    verifier=derive(password,salt)
    return bool(record and hmac.compare_digest(verifier,record['hash']))
def revision(record):return hashlib.sha256(json.dumps(record,sort_keys=True).encode()).hexdigest()
def save(data):
    p=path();os.umask(0o077)
    fd,name=tempfile.mkstemp(prefix='.staff-',dir=p.parent);tmp=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,sort_keys=True);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
def main():
    a=argparse.ArgumentParser();a.add_argument('action',choices=('set','remove','list'));a.add_argument('username',nargs='?');v=a.parse_args();data=load() or {}
    if v.action=='list':print('\n'.join(sorted(data)) or 'No staff accounts');return
    name=v.username or ''
    if not NAME.fullmatch(name):a.error('Use 2–32 lowercase letters, numbers, dots, dashes or underscores')
    if v.action=='remove':
        if name not in data:a.error('Account not found')
        del data[name];save(data);print('PASS: account revoked; old sessions invalid.');return
    p=getpass.getpass('New password (12+ characters; a passphrase is fine): ')
    if not 12<=len(p)<=256 or not p.strip():a.error('Password must be 12–256 characters')
    if p!=getpass.getpass('Confirm password: '):a.error('Passwords do not match')
    salt=secrets.token_hex(16);data[name]={'salt':salt,'hash':derive(p,salt)};save(data)
    print('PASS: staff account saved; old shared-key login disabled and previous sessions for this user revoked.')
if __name__=='__main__':main()
