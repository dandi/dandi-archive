from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    'user_agent',
    [
        'BadBot/1.0 (data retrieval; mailto:someone@example.com)',
        'Mozilla/5.0 (compatible; badbot/2.3)',
    ],
    ids=['exact', 'case-insensitive'],
)
def test_blocked_user_agent(api_client, settings, user_agent):
    settings.DANDI_BLOCKED_USER_AGENTS = ['OtherBot', 'BadBot']

    # This test deliberately lacks database access, so it also asserts that a blocked request is
    # rejected before the view (which queries the database) can run.
    resp = api_client.get('/api/dandisets/', {'search': 'foo'}, HTTP_USER_AGENT=user_agent)

    assert resp.status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(
    'headers',
    [{'HTTP_USER_AGENT': 'dandi/0.85.0 requests/2.34.2 CPython/3.13.1'}, {}],
    ids=['other-user-agent', 'no-user-agent'],
)
def test_unblocked_user_agent(api_client, settings, headers):
    # Test nothing is blocked by default
    assert api_client.get('/api/info/', HTTP_USER_AGENT='BadBot/1.0').status_code == 200

    # Add blocked user agent that isn't triggered
    settings.DANDI_BLOCKED_USER_AGENTS = ['BadBot']
    assert api_client.get('/api/info/', **headers).status_code == 200
