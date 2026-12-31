from datetime import datetime, timedelta

import pytest

import app as app_module
from app import can_delete_feedback


NOW = datetime(2030, 1, 1, 12, 0, 0)


def test_owner_can_delete_within_five_minutes():
    created = NOW - timedelta(minutes=5)
    assert can_delete_feedback(1, False, 1, created, NOW)


def test_owner_cannot_delete_after_five_minutes():
    created = NOW - timedelta(minutes=5, seconds=1)
    assert not can_delete_feedback(1, False, 1, created, NOW)


def test_other_user_cannot_delete_even_within_window():
    assert not can_delete_feedback(2, False, 1, NOW, NOW)


def test_admin_can_delete_any_feedback_at_any_time():
    old = NOW - timedelta(days=30)
    assert can_delete_feedback(2, True, 1, old, NOW)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module, 'ensure_db', lambda: None)
    app_module.app.config['TESTING'] = True
    return app_module.app.test_client()


def test_health_does_not_touch_database(client, monkeypatch):
    def boom():
        raise AssertionError('database touched')
    monkeypatch.setattr(app_module, 'ensure_db', boom)
    assert client.get('/health').status_code == 200


def test_admin_pages_require_login(client):
    response = client.get('/admin')
    assert response.status_code == 302
    assert '/login' in response.headers['Location']


SIGNUP = {
    'first_name': 'Jane', 'last_name': 'Doe', 'email': 'Jane@Example.com',
    'username': 'jane_doe', 'password': 'password123', 'csrf_token': 'token',
}


def post_signup(client, monkeypatch, existing_emails=(), **overrides):
    inserts = []
    monkeypatch.setattr(
        app_module, 'fetch_one',
        lambda sql, args=(): {'id': 1} if 'email' in sql and args[0] in existing_emails else None,
    )
    monkeypatch.setattr(app_module, 'execute', lambda sql, args=(): inserts.append(args))
    with client.session_transaction() as session:
        session['csrf_token'] = 'token'
    return client.post('/signup', data={**SIGNUP, **overrides}), inserts


def test_signup_stores_profile_with_lowercased_email(client, monkeypatch):
    response, inserts = post_signup(client, monkeypatch)
    assert response.status_code == 302
    assert inserts[0][:4] == ('jane_doe', 'Jane', 'Doe', 'jane@example.com')


@pytest.mark.parametrize('overrides', [
    {'first_name': '  '},
    {'last_name': 'x' * 51},
    {'email': 'not-an-email'},
])
def test_signup_rejects_invalid_profile(client, monkeypatch, overrides):
    response, inserts = post_signup(client, monkeypatch, **overrides)
    assert response.status_code == 400
    assert inserts == []


def test_signup_rejects_duplicate_email_case_insensitively(client, monkeypatch):
    response, inserts = post_signup(client, monkeypatch, existing_emails=('jane@example.com',))
    assert response.status_code == 400
    assert b'already exists' in response.data
    assert inserts == []
