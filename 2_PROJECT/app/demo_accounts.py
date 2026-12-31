# Writes the four demo accounts (see auth.py) to .streamlit/secrets.toml in the current folder, which is
# where Streamlit looks when the app is launched from that folder. Run it from the project folder:
#   uv run python 2_PROJECT/app/demo_accounts.py
# reception, verifier and auditor get the public demo password on the sign-in page (auth.DEMO_PASSWORD). admin gets a
# private one: the script asks for it (or reads DEMO_PASSWORD_ADMIN) and refuses the public one. Only salted hashes are
# stored. Other secrets already in the file are kept; earlier demo accounts are replaced. The file is git-ignored.
from getpass import getpass
from pathlib import Path
import os, re, sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from auth import DEMO_PASSWORD, hash_password, ROLES

ACCOUNTS = [('admin', 'Demo Admin', 'admin'), ('reception', 'Demo Receptionist', 'receptionist'),
            ('verifier', 'Demo Insurance Verifier', 'verifier'), ('auditor', 'Demo Audit Reviewer', 'auditor')]


def problem(password):
    """What is wrong with an admin password, or ''."""
    if len(password) < 8:
        return 'Use at least 8 characters.'
    if password.lower() == DEMO_PASSWORD.lower():
        return 'That is the public demo password. Choose a private one for admin.'
    return ''


def admin_password():
    env = os.environ.get('DEMO_PASSWORD_ADMIN')
    if env:
        if problem(env):
            sys.exit(f'DEMO_PASSWORD_ADMIN: {problem(env)}')
        return env
    while True:
        p = getpass('Private password for admin: ')
        if problem(p):
            print(f'  {problem(p)}')
        elif p != getpass('  Again: '):
            print('  They don\'t match.')
        else:
            return p


def secrets_text(old, admin):
    """The secrets file: what it had, with the demo accounts replaced."""
    if problem(admin):
        raise ValueError(problem(admin))
    kept = re.sub(r'(?ms)^\[demo_users\.[^\]]*\][^\n]*\n.*?(?=^\[(?!demo_users\.)|\Z)', '', old)
    kept = re.sub(r'(?m)^# Demo accounts \(synthetic data only\).*\n?', '', kept).rstrip()
    blocks = [f'[demo_users.{u}]\nname = "{n}"\nrole = "{r}"\n'
              f'password_hash = "{hash_password(admin if r == "admin" else DEMO_PASSWORD)}"\n' for u, n, r in ACCOUNTS]
    return ((kept + '\n\n' if kept else '') + '# Demo accounts (synthetic data only), written by 2_PROJECT/app/demo_accounts.py\n'
            + '\n'.join(blocks))


def main():
    path = Path.cwd() / '.streamlit/secrets.toml'
    text = secrets_text(path.read_text() if path.exists() else '', admin_password())
    path.parent.mkdir(exist_ok=True)
    path.touch(mode=0o600)
    path.chmod(0o600)             # only this user can read it
    path.write_text(text)
    print(f'Wrote {len(ACCOUNTS)} demo accounts to {path}:')
    for u, n, r in ACCOUNTS:
        print(f'  {u:<10} {ROLES[r][0]}')
    print('Restart the app to pick them up.')


if __name__ == '__main__':
    main()
