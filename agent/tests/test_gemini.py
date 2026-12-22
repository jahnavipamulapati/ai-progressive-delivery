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


def make_client(handler, api_key="test-key"):
    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport)
    return GeminiClient(api_key=api_key, client=http)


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
