# Writes the four demo accounts (see auth.py) to .streamlit/secrets.toml in the current folder, which is
# where Streamlit looks when the app is launched from that folder. Run it from the project folder:
#   uv run python 2_PROJECT/app/demo_accounts.py
# It asks for each account's password (or reads DEMO_PASSWORD_ADMIN, DEMO_PASSWORD_RECEPTION,
# DEMO_PASSWORD_VERIFIER and DEMO_PASSWORD_AUDITOR) and stores only a salted hash. Other secrets already in
# the file are kept; earlier demo accounts are replaced. The file is git-ignored.
from getpass import getpass
from pathlib import Path
import os, re, sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from auth import hash_password, ROLES

ACCOUNTS = [('admin', 'Demo Admin', 'admin'), ('reception', 'Demo Receptionist', 'receptionist'),
            ('verifier', 'Demo Insurance Verifier', 'verifier'), ('auditor', 'Demo Audit Reviewer', 'auditor')]


def password_for(username):
    env = os.environ.get(f'DEMO_PASSWORD_{username.upper()}')
    if env:
        return env
    while True:
        p = getpass(f'Password for {username}: ')
        if len(p) < 8:
            print('  Use at least 8 characters.')
        elif p != getpass('  Again: '):
            print('  They don\'t match.')
        else:
            return p


def main():
    path = Path.cwd() / '.streamlit/secrets.toml'
    blocks = [f'[demo_users.{u}]\nname = "{n}"\nrole = "{r}"\npassword_hash = "{hash_password(password_for(u))}"\n'
              for u, n, r in ACCOUNTS]
    old = path.read_text() if path.exists() else ''
    # Drop earlier [demo_users.*] tables, keeping everything else in the file.
    kept = re.sub(r'(?ms)^\[demo_users\.[^\]]*\]\n.*?(?=^\[(?!demo_users\.)|\Z)', '', old).rstrip()
    path.parent.mkdir(exist_ok=True)
    path.write_text((kept + '\n\n' if kept else '') + '# Demo accounts (synthetic data only), written by 2_PROJECT/app/demo_accounts.py\n'
                    + '\n'.join(blocks))
    print(f'Wrote {len(ACCOUNTS)} demo accounts to {path}:')
    for u, n, r in ACCOUNTS:
        print(f'  {u:<10} {ROLES[r][0]}')
    print('Restart the app to pick them up.')


if __name__ == '__main__':
    main()
