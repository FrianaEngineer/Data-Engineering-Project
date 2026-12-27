# Demo sign-in and role permissions for the Streamlit app (synthetic data only; not production security).
# Accounts live in Streamlit's local secrets file, .streamlit/secrets.toml in the folder the app is launched
# from (git-ignored), one table per account with a salted PBKDF2 password hash, never the password itself:
#   [demo_users.admin]
#   name = "Demo Admin"
#   role = "admin"
#   password_hash = "pbkdf2_sha256$200000$<salt hex>$<hash hex>"
# demo_accounts.py writes that file. Signing in keeps the account in this browser session only: signing
# out, or reloading the page, signs out.
# Pages and actions ask can(permission); actions that change something call require(permission) first,
# so a restricted action never runs even if its button were somehow reached.
import hashlib, hmac, secrets as token

import streamlit as st

ITERATIONS = 200_000

# permission -> what it allows
PERMISSIONS = {
    'page.home': 'Home page (your tasks)',
    'page.summary': 'Summary page',
    'page.ask': 'Ask the data page (questions answered from core)',
    'page.daily': 'Daily patients page',
    'page.gates': 'Gates & pipeline run page',
    'page.issues': 'Rows to review page',
    'page.audit': 'Audit trail page',
    'page.report': 'Change report page',
    'page.flags': 'Flags page',
    'page.tools': 'Technical tools pages (run logs, ingest log, database queries)',
    'page.approvals': 'Approvals page (change requests)',
    'page.requests': 'My requests page (your change requests)',
    'page.cases': 'Insurance changes page',
    'cases.view': 'see coverage verification cases and their log',
    'cases.verify': 'verify a coverage change, or send it back with a reason',
    'cases.resubmit': 'fix a coverage change that was sent back and resend it to the verifier',
    'changes.approve': 'approve or reject another person\'s change to roster rows entered before today',
    'daily.view': 'view daily rosters and the daily snapshot',
    'daily.edit': 'add and correct daily rosters (the pipeline then runs automatically)',
    'day.archive': 'archive or restore a whole day',
    'pipeline.run': 'run the full pipeline manually',
    'readmission.confirm': 'confirm a readmission',
    'run.status': 'see the latest run status',
    'issues.view': 'see rows to review',
    'audit.view': 'see the audit trail',
    'changes.view': 'see what changed on a day',
    'report.all': 'see the change report for every field',
    'report.coverage': 'see the change report for coverage only',
    'forms.attach': 'attach insurance forms (upload, or fill out sections 1-4)',
    'forms.open': 'open attached insurance forms',
    'forms.verify': 'complete the staff verification section (5) of a form',
    'flags.view': 'see flag history',
    'flags.resolve': 'resolve a flag',
    'runs.view': 'see run history',
    'admin.tools': 'pipeline step logs, file changes, ingest log, day history and database queries',
}

# Only the Insurance Verifier records coverage decisions; the Admin submits and tracks forms like reception.
ROLES = {
    'admin': ('Admin', set(PERMISSIONS) - {'cases.verify', 'forms.verify'}),
    'receptionist': ('Receptionist', {'page.home', 'page.daily', 'page.gates', 'page.issues', 'page.requests',
                                      'page.cases', 'daily.view', 'daily.edit', 'run.status', 'issues.view',
                                      'changes.view', 'forms.attach', 'cases.view', 'cases.resubmit'}),
    'verifier': ('Insurance Verifier', {'page.cases', 'page.report', 'report.coverage', 'forms.open', 'forms.verify',
                                        'cases.view', 'cases.verify'}),
    # The Audit Reviewer changes no data, but is the second person (checker) for an Admin's change request.
    'auditor': ('Audit Reviewer', {'page.approvals', 'page.audit', 'page.flags', 'run.status',
                                   'audit.view', 'flags.view', 'runs.view', 'changes.approve'}),
}

# Shown on the sign-in page so anyone can try the demo: (username, what that role can do). The password is public
# on purpose (synthetic data only). It is only displayed here: sign-in still checks the hashes in the secrets file,
# so if the accounts get a new password, change it here too.
DEMO_PASSWORD = 'Challenger1'
DEMO_LOGINS = [
    ('admin', 'Sees almost everything: the summary, daily patients, approvals and the technical tools'),
    ('reception', 'Adds and corrects the daily patient list and attaches insurance forms'),
    ('verifier', 'Verifies insurance changes or sends them back with a reason'),
    ('auditor', 'Reviews the audit trail and approves or rejects an admin\'s change requests'),
]


def hash_password(password, salt=None, iterations=ITERATIONS):
    salt = salt or token.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), iterations).hex()
    return f'pbkdf2_sha256${iterations}${salt}${digest}'


def check_password(password, stored):
    try:
        scheme, iterations, salt, digest = stored.split('$')
    except (AttributeError, ValueError):
        return False
    return scheme == 'pbkdf2_sha256' and hmac.compare_digest(hash_password(password, salt, int(iterations)), stored)


# {username: {name, role, password_hash}} from the secrets file, or None when none is configured.
def accounts():
    try:
        users = st.secrets.get('demo_users')
    except Exception:
        return None
    return {u: dict(a) for u, a in users.items()} if users else None


def user():
    return st.session_state.get('auth_user')


def role_label(role=None):
    role = role or (user() or {}).get('role')
    return ROLES[role][0] if role in ROLES else '—'


def can(permission):
    u = user()
    return bool(u) and permission in ROLES.get(u['role'], ('', set()))[1]


def require(permission):
    if not can(permission):
        st.error(f'Not allowed: your role ({role_label()}) can\'t {PERMISSIONS.get(permission, permission)}.')
        st.stop()


def sign_in(username, password):
    a = (accounts() or {}).get((username or '').strip())
    # Check a hash even for an unknown name, so a wrong name and a wrong password take the same time.
    ok = check_password(password or '', a['password_hash'] if a else hash_password('x'))
    if not (a and ok and a.get('role') in ROLES):
        return False
    st.session_state['auth_user'] = {'username': username.strip(), 'name': a.get('name') or username, 'role': a['role']}
    return True


def sign_out():
    st.session_state.clear()


def sign_in_page():
    st.title('🏥 Patient Pipeline')
    st.caption('Demo with synthetic data. Sign in with one of the demo accounts.')
    if accounts() is None:
        st.error('No demo accounts are configured. From the project folder run '
                 '`uv run python 2_PROJECT/app/demo_accounts.py`, then restart the app.')
        return
    with st.form('sign_in'):
        name = st.text_input('Username')
        password = st.text_input('Password', type='password')
        if st.form_submit_button('Sign in', type='primary'):
            if sign_in(name, password):
                st.rerun()
            st.error('Wrong username or password.')
    demo_logins()


def demo_logins():
    st.subheader('Demo logins')
    st.markdown(f'Pick a role to try. The password is the same for all of them: `{DEMO_PASSWORD}`')
    st.markdown('| Username | What this role does |\n|---|---|\n'
                + '\n'.join(f'| `{name}` | {does} |' for name, does in DEMO_LOGINS))
    st.caption('Everyone shares the same demo data, so other visitors will see any changes you make.')
