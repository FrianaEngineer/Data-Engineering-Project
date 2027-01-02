# Who is signed in, kept on the server so that reloading the page doesn't sign anyone out. The browser holds only a random
# token (a cookie); this module holds what it stands for, under the token's hash, and ends a session after IDLE seconds
# without activity. The role never comes from the browser. Kept in memory: restarting the app signs everyone out.
# streamlit_app.py doesn't reload this module the way it reloads the others, because the sessions live in it.
import hashlib
import secrets
import threading
import time

IDLE = 5 * 60

_lock = threading.RLock()
_open = {}          # sha256(token) -> {'user', 'proof', 'seen', 'drafts'}
_left = {}          # username -> rows typed but not saved when their session ended, given back at the next sign-in
now = time.monotonic


def _key(token):
    return hashlib.sha256(str(token).encode()).hexdigest()


def _end(key):
    s = _open.pop(key, None)
    if s and any(s['drafts'].values()):
        _left[s['user']['username']] = s['drafts']


def _sweep():
    for k in [k for k, s in _open.items() if now() - s['seen'] >= IDLE]:
        _end(k)


def open_for(user, proof=None):
    """Start a session and return its token. proof: what sign-in checked (the account's password hash); auth.py ends the
    session when the account no longer matches it."""
    token = secrets.token_urlsafe(32)
    with _lock:
        _sweep()
        _open[_key(token)] = {'user': dict(user), 'proof': proof, 'seen': now(), 'drafts': _left.pop(user['username'], {})}
    return token


def get(token):
    """The session a token stands for, or None when there is none or it was idle too long. Looking is not activity."""
    if not token:
        return None
    with _lock:
        _sweep()
        return _open.get(_key(token))


def touch(token):
    """The person did something: the idle time starts again. False when the session has already ended."""
    with _lock:
        s = get(token)
        if s:
            s['seen'] = now()
        return bool(s)


def seconds_left(token):
    with _lock:
        s = get(token)
        return max(0, IDLE - (now() - s['seen'])) if s else 0


def close(token):
    with _lock:
        _end(_key(token))
