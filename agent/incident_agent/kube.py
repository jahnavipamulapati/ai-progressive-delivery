"""A read-only HTTP client for the Kubernetes API.

The official client library is used only to load credentials: a kubeconfig on a
laptop, or the pod's service account inside the cluster. Requests themselves go
through httpx, like every other collector, so they are easy to test.
"""
import ssl
from collections.abc import Generator

import httpx
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config


class _Auth(httpx.Auth):
    """Adds the current token to every request. In-cluster tokens rotate, so read it each time."""

    def __init__(self, configuration: k8s_client.Configuration):
        self.configuration = configuration

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        if self.configuration.refresh_api_key_hook:
            self.configuration.refresh_api_key_hook(self.configuration)
        # auth_settings() is the library's own view of the credentials. Reading
        # api_key["authorization"] directly misses the in-cluster token, which
        # kubernetes 37 stores under "BearerToken": no header, anonymous, 403.
        token = self.configuration.auth_settings().get("BearerToken", {}).get("value")
        if token:
            request.headers["Authorization"] = token
        yield request


def connect() -> tuple[httpx.Client, str]:
    """Returns an HTTP client for the cluster, and the API server address."""
    try:
        k8s_config.load_incluster_config()
    except k8s_config.ConfigException:
        k8s_config.load_kube_config()
    configuration = k8s_client.Configuration.get_default_copy()

    context = ssl.create_default_context(cafile=configuration.ssl_ca_cert or None)
    if configuration.cert_file and configuration.key_file:
        context.load_cert_chain(configuration.cert_file, configuration.key_file)
    http = httpx.Client(verify=context, auth=_Auth(configuration), timeout=15.0)
    return http, configuration.host.rstrip("/")
