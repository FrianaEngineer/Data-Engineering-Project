# Staying signed in across reloads, signing out after five idle minutes, and rows that were typed but not saved.
import pytest
import streamlit as st

import auth, sessions

REC = {'username': 'reception', 'name': 'Rec', 'role': 'receptionist'}


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(sessions, 'now', lambda: t[0])
    monkeypatch.setattr(sessions, '_open', {})
    monkeypatch.setattr(sessions, '_left', {})
    return t


@pytest.fixture
def page(monkeypatch):
    """One browser page: its session state, and the cookie the browser would send."""
    state, cookie = {}, {}
    monkeypatch.setattr(st, 'session_state', state)
    monkeypatch.setattr(auth, '_cookie', lambda: cookie.get('token'))
    monkeypatch.setattr(auth, 'accounts', lambda: {'reception': {'name': 'Rec', 'role': ROLE[0], 'password_hash': HASH}})
    ROLE[0] = 'receptionist'
    return state, cookie


ROLE, HASH = ['receptionist'], auth.hash_password('pw', iterations=1)


def signed_in(page):
    assert auth.sign_in('reception', 'pw')
    page[1]['token'] = page[0]['auth_token']


def test_a_reload_stays_signed_in_with_the_role_from_the_server(page):
    signed_in(page)
    page[0].clear()                      # a reload: a new page, the same cookie
    auth.resume()
    assert auth.user() == REC and auth.can('daily.edit') and not auth.can('pipeline.run')


def test_five_idle_minutes_sign_out_and_activity_starts_them_again(page, clock):
    signed_in(page)
    clock[0] += 299
    auth.resume()                        # activity
    clock[0] += 299
    assert auth.user() and sessions.seconds_left(page[1]['token']) == 1      # looking doesn't count as activity
    clock[0] += 1
    assert auth.user() is None and not auth.can('page.home')    # refused at once, before the page has run again
    auth.resume()
    assert 'auth_user' not in page[0] and 'signed out after 5 minutes' in page[0]['signed_out_why']
    page[0].clear()
    auth.resume()                        # the old cookie opens nothing
    assert auth.user() is None


def test_signing_out_ends_it_in_every_tab_and_for_the_cookie(page):
    signed_in(page)
    other_tab = dict(page[0])
    auth.sign_out()
    auth.resume()
    assert auth.user() is None
    page[0].clear()
    page[0].update(other_tab)
    assert auth.user() is None


@pytest.mark.parametrize('token', ['', 'made-up', 'reception', None])
def test_a_made_up_cookie_opens_nothing(page, token):
    signed_in(page)
    page[0].clear()
    page[1]['token'] = token
    auth.resume()
    assert auth.user() is None


def test_an_account_whose_role_changed_has_to_sign_in_again(page):
    signed_in(page)
    ROLE[0] = 'auditor'
    auth.resume()
    assert auth.user() is None


def test_the_token_is_not_kept_as_it_is(page):
    signed_in(page)
    assert page[1]['token'] not in str(sessions._open)


def test_unsaved_rows_survive_a_reload_and_an_idle_sign_out(page, clock):
    signed_in(page)
    auth.drafts()['rows'] = {'a day': 'typed'}
    page[0].clear()
    auth.resume()
    assert auth.drafts()['rows'] == {'a day': 'typed'}
    clock[0] += 400
    auth.resume()
    signed_in(page)
    assert auth.drafts()['rows'] == {'a day': 'typed'}
