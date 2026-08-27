"""API contract tests.

External sources are stubbed so these run offline: the point is the CONTRACT
and the failure behaviour, not the upstream network.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.http_client import SourceUnavailable

client = TestClient(app)


class TestHealth:
    def test_health_ok(self):
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["data_mode"] in ("live", "demo")

    def test_health_never_leaks_secrets(self):
        """A health endpoint must not become a credential oracle."""
        raw = client.get("/api/health").text.lower()
        for forbidden in ("api_key", "password", "secret", "authorization", "bearer"):
            assert forbidden not in raw

    def test_health_reports_capability_booleans_only(self):
        cfg = client.get("/api/health").json()["config"]
        assert isinstance(cfg["llm_configured"], bool)
        assert isinstance(cfg["copernicus_configured"], bool)
        assert "openrouter_api_key" not in cfg


class TestSources:
    def test_registry_shape(self):
        body = client.get("/api/sources").json()
        assert body["sources"]
        for s in body["sources"]:
            assert s["licence"]
            assert s["attribution"]
            assert s["verified_status"] in (
                "verified_working",
                "verified_with_limitations",
                "not_verified_requires_credentials",
            )

    def test_declares_what_is_not_integrated(self):
        body = client.get("/api/sources").json()
        ids = {n["id"] for n in body["not_integrated"]}
        assert "incois_pfz" in ids, "ORCA must declare it has no INCOIS integration"

    def test_no_source_claims_to_be_an_official_advisory(self):
        for s in client.get("/api/sources").json()["sources"]:
            assert s["evidence_kind"] != "official_advisory" or s["verified_status"] == "verified_working"


class TestValidation:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/marine/weather?lat=999&lon=80",
            "/api/marine/weather?lat=13&lon=999",
            "/api/geospatial/check?lat=abc&lon=80",
            "/api/marine/fishing-zones?lat=13&lon=80&radius_km=-5",
            "/api/marine/fishing-zones?lat=13&lon=80&radius_km=99999",
        ],
    )
    def test_invalid_input_rejected(self, path):
        assert client.get(path).status_code == 422

    def test_empty_chat_message_rejected(self):
        assert client.post("/api/chat", json={"message": ""}).status_code == 422

    def test_oversized_chat_message_rejected(self):
        assert client.post("/api/chat", json={"message": "a" * 5000}).status_code == 422

    def test_unknown_gis_layer_404(self):
        assert client.get("/api/gis/definitely_not_a_layer").status_code == 404

    def test_unknown_analysis_404(self):
        assert client.get("/api/risk/nope").status_code == 404


class TestGracefulDegradation:
    def test_upstream_failure_returns_503_not_500(self, monkeypatch):
        async def boom(*args, **kwargs):
            raise SourceUnavailable("open_meteo_weather", "simulated outage")

        monkeypatch.setattr("app.main.open_meteo.fetch_weather", boom)
        r = client.get("/api/marine/weather?lat=13.08&lon=80.27")
        assert r.status_code == 503
        assert "unavailable" in r.json()["detail"].lower()

    def test_alerts_survive_a_dead_source(self, monkeypatch):
        """One failing source must not take down the endpoint."""

        async def boom(*args, **kwargs):
            raise SourceUnavailable("open_meteo_marine", "simulated outage")

        monkeypatch.setattr("app.main.open_meteo.fetch_marine", boom)
        r = client.get("/api/alerts?lat=13.08&lon=80.27")
        assert r.status_code == 200
        body = r.json()
        assert body["sources_unavailable"], "a dead source must be declared, not hidden"

    def test_fishing_zones_refuses_when_ocean_data_absent(self, monkeypatch):
        async def boom(*args, **kwargs):
            raise SourceUnavailable("noaa_erddap_sst", "simulated outage")

        monkeypatch.setattr("app.main.erddap.fetch_sst_field", boom)
        monkeypatch.setattr("app.main.erddap.fetch_chlorophyll_field", boom)
        r = client.get("/api/marine/fishing-zones?lat=13.2&lon=80.5&radius_km=20")
        assert r.status_code == 200
        body = r.json()
        assert body["sufficient_data"] is False
        assert body["ranked"] == []
        assert body["is_official_advisory"] is False


class TestPlan:
    def test_plan_endpoint_exposes_task_graph(self):
        body = client.get("/api/query/plan?q=Is it safe to fish near Chennai tomorrow morning?").json()
        assert body["understanding"]["intent"] == "safe_fishing"
        assert body["plan"]["nodes"]
        assert body["plan"]["stages"]

    def test_plan_differs_by_intent(self):
        a = client.get("/api/query/plan?q=Find fishing areas near Chennai").json()
        b = client.get("/api/query/plan?q=restricted zones near Chennai").json()
        assert a["plan"]["stages"] != b["plan"]["stages"]


class TestLocationSearch:
    def test_gazetteer_hit(self):
        body = client.get("/api/location/search?q=Rameswaram").json()
        assert body["count"] >= 1
        assert body["results"][0]["source"].startswith("ORCA curated")

    def test_results_carry_native_names(self):
        r = client.get("/api/location/search?q=Chennai").json()["results"][0]
        assert r["name_ta"] and r["name_hi"]


class TestChatContract:
    def test_chat_returns_disclaimer_and_provenance(self):
        r = client.post(
            "/api/chat", json={"message": "Are there restricted marine zones near Thoothukudi?"}
        )
        assert r.status_code == 200
        body = r.json()
        assert body["disclaimer"]
        assert body["analysis_id"]
        assert body["agent_results"], "agent execution must be reported"
        for result in body["agent_results"]:
            assert result["status"] in (
                "completed",
                "failed",
                "skipped",
                "unavailable",
                "running",
                "pending",
            )

    def test_clarification_when_location_missing(self):
        body = client.post("/api/chat", json={"message": "Is it safe tomorrow?"}).json()
        assert body["understanding"]["needs_clarification"] is True
        assert body["understanding"]["clarification_question"]
