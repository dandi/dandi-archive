from __future__ import annotations

from ipaddress import IPv4Address
from secrets import randbits

import pytest
from rest_framework.throttling import AnonRateThrottle

from dandiapi.api.tests.factories import UserFactory

ANON_RATE_LIMIT = 2


@pytest.fixture
def throttled_api_client(api_client, mocker):
    # Throttle classes read their rates at import time, so settings can't be overridden instead
    mocker.patch.object(AnonRateThrottle, 'THROTTLE_RATES', {'anon': f'{ANON_RATE_LIMIT}/minute'})
    # Anonymous request history is keyed by address in a cache which outlives the test, so use a
    # unique address to stay independent of other tests.
    api_client.defaults['REMOTE_ADDR'] = str(IPv4Address(randbits(32)))
    return api_client


@pytest.mark.ai_generated
@pytest.mark.django_db
def test_throttle_anonymous(throttled_api_client):
    for _ in range(ANON_RATE_LIMIT):
        assert throttled_api_client.get('/api/info/').status_code == 200

    resp = throttled_api_client.get('/api/info/')
    assert resp.status_code == 429
    assert 0 < int(resp.headers['Retry-After']) <= 60


@pytest.mark.ai_generated
@pytest.mark.django_db
def test_throttle_anonymous_per_address(throttled_api_client):
    for _ in range(ANON_RATE_LIMIT):
        assert throttled_api_client.get('/api/info/').status_code == 200
    assert throttled_api_client.get('/api/info/').status_code == 429

    other_address = str(IPv4Address(randbits(32)))
    assert throttled_api_client.get('/api/info/', REMOTE_ADDR=other_address).status_code == 200


@pytest.mark.ai_generated
@pytest.mark.django_db
def test_throttle_authenticated_exempt(throttled_api_client):
    throttled_api_client.force_authenticate(user=UserFactory.create())

    for _ in range(ANON_RATE_LIMIT + 1):
        assert throttled_api_client.get('/api/info/').status_code == 200
