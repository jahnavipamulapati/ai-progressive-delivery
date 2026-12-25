import ssl

import httpx
from kubernetes import client as k8s_client
from kubernetes import config as k8s_config

from incident_agent import kube as kube_module
from incident_agent.kube import connect


def configuration(token: str) -> k8s_client.Configuration:
    cfg = k8s_client.Configuration()
    cfg.host = "https://127.0.0.1:6443/"
    cfg.api_key = {"authorization": token}
    cfg.api_key_prefix = {"authorization": "Bearer"}
    return cfg


def sent_headers(http: httpx.Client, base: str) -> httpx.Headers:
    request = httpx.Request("GET", base + "/api")
    return next(http.auth.auth_flow(request)).headers


def test_laptop_credentials_are_used_when_not_in_a_cluster(monkeypatch):
    def not_in_cluster():
        raise k8s_config.ConfigException("not in a cluster")

    monkeypatch.setattr(k8s_config, "load_incluster_config", not_in_cluster)
    monkeypatch.setattr(k8s_config, "load_kube_config",
                        lambda: k8s_client.Configuration.set_default(configuration("laptop-token")))
    http, base = connect()
    assert base == "https://127.0.0.1:6443"  # no trailing slash
    assert sent_headers(http, base)["Authorization"] == "Bearer laptop-token"


def test_the_service_account_is_used_inside_a_cluster(monkeypatch):
    def forbidden_call():
        raise AssertionError("the kubeconfig must not be read inside a cluster")

    monkeypatch.setattr(k8s_config, "load_incluster_config",
                        lambda: k8s_client.Configuration.set_default(configuration("pod-token")))
    monkeypatch.setattr(k8s_config, "load_kube_config", forbidden_call)
    http, base = connect()
    assert sent_headers(http, base)["Authorization"] == "Bearer pod-token"


def test_a_rotated_token_is_picked_up_on_the_next_request(monkeypatch):
    cfg = configuration("first-token")

    def rotate(c):
        c.api_key = {"authorization": "second-token"}

    cfg.refresh_api_key_hook = rotate
    monkeypatch.setattr(k8s_config, "load_incluster_config", lambda: k8s_client.Configuration.set_default(cfg))
    http, base = connect()
    assert sent_headers(http, base)["Authorization"] == "Bearer second-token"


def test_the_real_in_cluster_loader_produces_an_authorization_header(monkeypatch, tmp_path):
    """Uses the library's own loader, not a hand-built configuration, so a change in
    where it stores the token cannot silently turn requests into anonymous ones."""
    (tmp_path / "token").write_text("real-pod-token")
    (tmp_path / "ca.crt").write_text("placeholder")
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.96.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")

    def load_incluster():
        cfg = k8s_client.Configuration()
        k8s_config.incluster_config.InClusterConfigLoader(
            str(tmp_path / "token"), str(tmp_path / "ca.crt")
        ).load_and_set(cfg)
        k8s_client.Configuration.set_default(cfg)

    monkeypatch.setattr(k8s_config, "load_incluster_config", load_incluster)
    monkeypatch.setattr(k8s_config, "load_kube_config", lambda: (_ for _ in ()).throw(AssertionError))
    # the CA file here is a placeholder, so skip reading it; only the token matters
    plain_context = ssl.create_default_context()
    monkeypatch.setattr(kube_module.ssl, "create_default_context", lambda cafile=None: plain_context)
    http, base = connect()
    assert sent_headers(http, base)["Authorization"].lower() == "bearer real-pod-token"
