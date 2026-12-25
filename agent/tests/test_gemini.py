"""Tests for the Gemini diagnosis client."""

import json

import httpx
import pytest

from incident_agent.gemini import GeminiClient, GeminiError


def valid_response() -> dict:
    return {
        "summary": "Application error rate increased.",
        "severity": "high",
        "likely_cause": "A recent configuration change may be responsible.",
        "evidence": [
            {
                "evidence_ref": "incident.status",
                "source": "alertmanager",
                "observation": "Application error rate increased.",
                "supports_cause": True,
            }
        ],
        "confidence": 0.8,
        "recommended_actions": ["Review the recent configuration change."],
        "missing_information": [],
        "requires_human_approval": True,
    }


def make_client(handler, api_key="test-key", retry_delays=(), sleeps=None):
    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    return GeminiClient(
        api_key=api_key,
        client=http,
        retry_delays=retry_delays,
        sleep=(sleeps.append if sleeps is not None else (lambda _: None)),
    )


def test_successful_diagnosis_is_validated():
    def handler(request):
        assert request.headers["x-goog-api-key"] == "test-key"
        body = json.loads(request.content)
        config = body["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        assert "responseSchema" in config

        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": json.dumps(valid_response())}
                            ]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)
    diagnosis = client.diagnose({"incident": {"status": "firing"}})

    assert diagnosis.severity == "high"
    assert diagnosis.confidence == 0.8
    assert diagnosis.requires_human_approval is True
    client.close()


def test_missing_api_key_is_rejected(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(GeminiError, match="not configured"):
        GeminiClient()


def test_http_error_is_handled():
    def handler(request):
        return httpx.Response(503, text="Service unavailable")

    client = make_client(handler)

    with pytest.raises(GeminiError, match="API request failed"):
        client.diagnose({})

    client.close()


def test_invalid_json_is_handled():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": "not-json"}]}}
                ]
            },
        )

    client = make_client(handler)

    with pytest.raises(GeminiError, match="invalid or unexpected"):
        client.diagnose({})

    client.close()


def test_invalid_diagnosis_is_rejected():
    data = valid_response()
    data["requires_human_approval"] = False

    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(data)}]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)

    with pytest.raises(GeminiError, match="invalid or unexpected"):
        client.diagnose({})

    client.close()


def test_missing_candidate_is_handled():
    def handler(request):
        return httpx.Response(200, json={"candidates": []})

    client = make_client(handler)

    with pytest.raises(GeminiError, match="invalid or unexpected"):
        client.diagnose({})

    client.close()


def test_empty_response_text_is_handled():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": []}}
                ]
            },
        )

    client = make_client(handler)

    with pytest.raises(GeminiError, match="no diagnosis text"):
        client.diagnose({})

    client.close()


def test_invalid_model_output_is_not_accepted():
    data = valid_response()
    data["unexpected_action"] = "execute rollback"

    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(data)}]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)

    with pytest.raises(GeminiError, match="invalid or unexpected"):
        client.diagnose({})

    client.close()


def test_gemini_response_schema_includes_rollback_allowlist():
    def handler(request):
        body = json.loads(request.content)
        schema = body["generationConfig"]["responseSchema"]
        proposal = schema["properties"]["proposed_remediation"]

        assert proposal["type"] == "OBJECT"
        assert proposal["nullable"] is True
        assert proposal["properties"]["action"]["enum"] == ["rollback"]
        assert proposal["properties"]["namespace"]["enum"] == ["sample-app"]
        assert proposal["properties"]["rollout_name"]["enum"] == ["sample-app"]

        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(valid_response())}]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)
    diagnosis = client.diagnose({"incident": {"status": "firing"}})

    assert diagnosis.proposed_remediation is None
    client.close()


def test_gemini_accepts_valid_rollback_proposal():
    data = valid_response()
    data["proposed_remediation"] = {
        "action": "rollback",
        "namespace": "sample-app",
        "rollout_name": "sample-app",
        "requires_human_approval": True,
    }

    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(data)}]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)
    diagnosis = client.diagnose({"incident": {"status": "firing"}})

    assert diagnosis.proposed_remediation is not None
    assert diagnosis.proposed_remediation.action == "rollback"
    client.close()


@pytest.mark.parametrize(
    "proposal",
    [
        {
            "action": "restart",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
            "requires_human_approval": True,
        },
        {
            "action": "rollback",
            "namespace": "default",
            "rollout_name": "sample-app",
            "requires_human_approval": True,
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "another-app",
            "requires_human_approval": True,
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
            "requires_human_approval": False,
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
            "requires_human_approval": True,
            "command": "kubectl delete pods --all",
        },
    ],
)
def test_gemini_rejects_unallowlisted_remediation(proposal):
    data = valid_response()
    data["proposed_remediation"] = proposal

    def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(data)}]
                        }
                    }
                ]
            },
        )

    client = make_client(handler)

    with pytest.raises(GeminiError, match="invalid or unexpected"):
        client.diagnose({"incident": {"status": "firing"}})

    client.close()


def ok_reply():
    return httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": json.dumps(valid_response())}]}}]},
    )


def test_a_temporary_503_is_retried_and_then_succeeds():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503, text="overloaded") if len(calls) < 3 else ok_reply()

    sleeps = []
    client = make_client(handler, retry_delays=(2.0, 6.0), sleeps=sleeps)
    diagnosis = client.diagnose({"incident": {"status": "firing"}})

    assert diagnosis.severity == "high"
    assert len(calls) == 3
    assert sleeps == [2.0, 6.0]
    client.close()


def test_retries_stop_after_the_last_delay_and_report_the_status():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503, text="overloaded")

    client = make_client(handler, retry_delays=(1.0, 1.0))
    with pytest.raises(GeminiError) as caught:
        client.diagnose({})

    assert len(calls) == 3  # first try plus two retries
    assert caught.value.status_code == 503
    client.close()


def test_a_client_error_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, text="bad request")

    sleeps = []
    client = make_client(handler, retry_delays=(2.0, 6.0), sleeps=sleeps)
    with pytest.raises(GeminiError) as caught:
        client.diagnose({})

    assert len(calls) == 1
    assert sleeps == []
    assert caught.value.status_code == 400
    client.close()


def test_a_timeout_is_retried():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("too slow", request=request)
        return ok_reply()

    client = make_client(handler, retry_delays=(1.0,))
    assert client.diagnose({"incident": {"status": "firing"}}).severity == "high"
    assert len(calls) == 2
    client.close()
