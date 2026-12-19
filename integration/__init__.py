"""An external system's view of Resolve: HTTP only, standard library only.

Nothing in this package imports `resolve`. It is what another team's service
would write to consume the API, and it is tested against a real server over a
real socket (tests/test_integration_client.py).
"""
