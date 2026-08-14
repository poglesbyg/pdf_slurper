"""HTTP-level tests for the submissions router.

This router produced every runtime bug found so far while sitting at 23%
coverage, so these exercise the endpoints through the real ASGI app rather
than calling handler functions directly - that way routing, response models
and error handling are all covered.
"""

import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import src.infrastructure.persistence.models as orm
from src.application.container import Container
from src.infrastructure.config.settings import Settings
from src.presentation.api.app import create_app
from src.presentation.api.v1.routers.submissions import get_container_dependency


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Real app wired to throwaway databases.

    Two are needed: the router reads submissions and lists samples from the v2
    container database, but the per-sample CRUD endpoints still go through the
    legacy pdf_slurper.db session. See test_sample_crud_uses_a_separate_database.
    """
    import pdf_slurper.db as legacy

    legacy_path = tmp_path / "legacy.db"
    monkeypatch.setattr(legacy, "DEFAULT_DB_PATH", legacy_path)
    legacy.init_db(legacy_path)

    settings = Settings(
        environment="testing",
        database_url=f"sqlite:///{tmp_path}/api.db",
    )
    container = Container(settings)
    container.database.create_tables()

    app = create_app()
    app.dependency_overrides[get_container_dependency] = lambda: container

    # raise_server_exceptions=False so unhandled errors exercise the app's
    # exception handler and return 500, as they would in production.
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, container

    app.dependency_overrides.clear()
    container.close()


def _seed_legacy(submission_id, sample_id="legacy-s0"):
    """Insert a submission+sample into the legacy database.

    The sample CRUD endpoints resolve records there rather than in the v2
    database the rest of the router uses.
    """
    import pdf_slurper.db as legacy

    with legacy.open_session() as session:
        session.add(
            legacy.Submission(
                id=submission_id,
                created_at=datetime.now(),
                source_file="legacy.pdf",
                source_sha256=f"legacy-{submission_id}",
                page_count=1,
            )
        )
        session.add(
            legacy.Sample(
                id=sample_id,
                submission_id=submission_id,
                name="Legacy Sample",
                row_index=0,
                table_index=0,
                page_index=0,
            )
        )
        session.commit()
    return sample_id


def _seed(container, *, submission_id=None, qc_values=("passed", "failed", None)):
    """Insert one submission with samples, returning its id."""
    submission_id = submission_id or str(uuid.uuid4())
    with container.database.get_session() as session:
        session.add(
            orm.SubmissionORM(
                id=submission_id,
                created_at=datetime.now(),
                source_file="seed.pdf",
                source_sha256=f"hash-{submission_id}",
                page_count=1,
                identifier="SEED-001",
                requester="Jane Doe",
                lab="Genomics Lab",
            )
        )
        for i, qc in enumerate(qc_values):
            session.add(
                orm.SampleORM(
                    id=f"{submission_id}-s{i}",
                    submission_id=submission_id,
                    row_index=i,
                    table_index=0,
                    page_index=0,
                    name=f"Sample {i}",
                    volume_ul=10.0 + i,
                    qc_status=qc,
                )
            )
        session.commit()
    return submission_id


class TestListAndGet:
    def test_list_submissions_empty(self, api):
        client, _ = api
        r = client.get("/api/v1/submissions/")
        assert r.status_code == 200
        assert r.json()["total"] == 0

    def test_list_submissions_returns_seeded(self, api):
        client, container = api
        _seed(container)
        r = client.get("/api/v1/submissions/")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 1
        assert body["items"][0]["metadata"]["lab"] == "Genomics Lab"

    def test_get_submission(self, api):
        client, container = api
        sid = _seed(container)
        r = client.get(f"/api/v1/submissions/{sid}")
        assert r.status_code == 200
        assert r.json()["id"] == sid

    def test_get_missing_submission_is_404(self, api):
        client, _ = api
        r = client.get(f"/api/v1/submissions/{uuid.uuid4()}")
        assert r.status_code == 404

    def test_pagination_is_applied(self, api):
        client, container = api
        for _ in range(3):
            _seed(container, qc_values=("passed",))
        r = client.get("/api/v1/submissions/?limit=2&offset=0")
        assert r.status_code == 200
        assert len(r.json()["items"]) == 2


class TestSamples:
    def test_list_samples(self, api):
        client, container = api
        sid = _seed(container, qc_values=("passed", "failed", None))
        r = client.get(f"/api/v1/submissions/{sid}/samples")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 3
        assert len(body["items"]) == 3
        assert body["items"][0]["name"] == "Sample 0"

    def test_list_samples_no_longer_leaks_internals(self, api):
        """The endpoint used to return debug info including the database URL."""
        client, container = api
        sid = _seed(container)
        body = client.get(f"/api/v1/submissions/{sid}/samples").json()
        assert "debug" not in body
        assert "trace" not in body
        assert "database_url" not in str(body)

    def test_unknown_submission_returns_empty_list(self, api):
        client, _ = api
        r = client.get(f"/api/v1/submissions/{uuid.uuid4()}/samples")
        assert r.status_code == 200
        assert r.json() == {"items": [], "total": 0}

    def test_create_and_fetch_sample(self, api):
        """Sample CRUD round-trips within the legacy database it operates on."""
        client, container = api
        sid = str(uuid.uuid4())
        _seed(container, submission_id=sid)
        _seed_legacy(sid)

        r = client.post(
            f"/api/v1/submissions/{sid}/samples",
            json={"name": "New Sample", "volume_ul": 42.0, "notes": "handle gently"},
        )
        assert r.status_code in (200, 201), r.text
        created = r.json()
        assert created["name"] == "New Sample"
        assert created["notes"] == "handle gently"

        got = client.get(f"/api/v1/submissions/{sid}/samples/{created['id']}")
        assert got.status_code == 200
        assert got.json()["id"] == created["id"]

    def test_update_sample(self, api):
        client, container = api
        sid = str(uuid.uuid4())
        _seed(container, submission_id=sid)
        sample_id = _seed_legacy(sid)

        # `name` is required even on PATCH: the endpoint takes SampleRequest
        # rather than the (unused) UpdateSampleRequest, so a partial update
        # omitting it is rejected with 422.
        r = client.patch(
            f"/api/v1/submissions/{sid}/samples/{sample_id}",
            json={"name": "Legacy Sample", "volume_ul": 99.0},
        )
        assert r.status_code == 200, r.text
        assert r.json()["volume_ul"] == 99.0

    def test_patch_sample_rejects_partial_update(self, api):
        """PATCH requires `name`, which is not partial-update semantics.

        UpdateSampleRequest exists with every field optional but is wired to
        nothing. Documented rather than changed: swapping the request model
        alters the API contract.
        """
        client, container = api
        sid = str(uuid.uuid4())
        _seed(container, submission_id=sid)
        sample_id = _seed_legacy(sid)

        r = client.patch(
            f"/api/v1/submissions/{sid}/samples/{sample_id}",
            json={"volume_ul": 99.0},
        )
        assert r.status_code == 422

    def test_sample_crud_uses_a_separate_database(self, api):
        """A sample created through the API never shows up in the sample list.

        POST/GET/PATCH/DELETE /{id}/samples/{sample_id} run against the legacy
        pdf_slurper.db, while GET /{id}/samples reads the v2 database, so
        writes through one are invisible to the other. Documented rather than
        fixed here: samples already written to the legacy database would be
        orphaned by switching the endpoints over, so it needs a migration
        decision, not just a code change.
        """
        client, container = api
        sid = str(uuid.uuid4())
        _seed(container, submission_id=sid, qc_values=())
        _seed_legacy(sid)

        created = client.post(
            f"/api/v1/submissions/{sid}/samples", json={"name": "Ghost Sample"}
        )
        assert created.status_code in (200, 201), created.text

        listed = client.get(f"/api/v1/submissions/{sid}/samples").json()
        names = [item["name"] for item in listed["items"]]
        assert "Ghost Sample" not in names, (
            "sample CRUD and sample listing now share a database - "
            "remove this test and assert the round-trip instead"
        )

    def test_legacy_qc_spelling_does_not_break_the_detail_endpoint(self, api):
        """Rows storing "pass"/"fail" must not 500 on load.

        QCStatus uses passed/failed, but the statistics query counts the short
        spellings too - so such a row was countable in /statistics yet raised
        ValueError when the submission was mapped to the domain model.
        """
        client, container = api
        sid = _seed(container, qc_values=("pass", "fail"))

        r = client.get(f"/api/v1/submissions/{sid}")
        assert r.status_code == 200, r.text

    def test_delete_sample(self, api):
        client, container = api
        sid = str(uuid.uuid4())
        _seed(container, submission_id=sid)
        sample_id = _seed_legacy(sid)

        r = client.delete(f"/api/v1/submissions/{sid}/samples/{sample_id}")
        assert r.status_code in (200, 204), r.text

        gone = client.get(f"/api/v1/submissions/{sid}/samples/{sample_id}")
        assert gone.status_code == 404


class TestStatistics:
    def test_global_statistics(self, api):
        client, container = api
        _seed(container, qc_values=("passed", "passed", "failed", None))
        r = client.get("/api/v1/submissions/statistics")
        assert r.status_code == 200
        body = r.json()
        assert body["total_submissions"] == 1
        assert body["total_samples"] == 4
        # Flat counts the dashboard binds to.
        assert body["passed_samples"] == 2
        assert body["failed_samples"] == 1
        assert body["pending_samples"] == 1

    def test_statistics_route_not_shadowed_by_submission_id(self, api):
        """/statistics must stay registered before /{submission_id}."""
        client, _ = api
        r = client.get("/api/v1/submissions/statistics")
        assert r.status_code == 200
        assert "total_submissions" in r.json()


class TestMutations:
    def test_put_updates_metadata(self, api):
        client, container = api
        sid = _seed(container)
        r = client.put(f"/api/v1/submissions/{sid}", json={"lab": "New Lab"})
        assert r.status_code == 200, r.text
        assert r.json()["metadata"]["lab"] == "New Lab"

        # Persisted, not just echoed.
        assert client.get(f"/api/v1/submissions/{sid}").json()["metadata"]["lab"] == "New Lab"

    def test_delete_submission(self, api):
        client, container = api
        sid = _seed(container)
        r = client.delete(f"/api/v1/submissions/{sid}")
        assert r.status_code in (200, 204), r.text
        assert client.get(f"/api/v1/submissions/{sid}").status_code == 404

    def test_upload_rejects_non_pdf(self, api):
        client, _ = api
        r = client.post(
            "/api/v1/submissions/",
            files={"pdf_file": ("notes.txt", b"not a pdf", "text/plain")},
            data={"storage_location": "Freezer A"},
        )
        assert r.status_code == 400
        assert "PDF" in r.json()["detail"]


class TestErrorHandling:
    def test_unexpected_errors_surface_as_logged_500(self, api, monkeypatch, caplog):
        """Endpoints no longer swallow defects into opaque 500s.

        Previously every endpoint caught Exception and returned str(e) with no
        traceback recorded, which is how a broken import survived unnoticed.
        Now it propagates to the app handler, which logs it.
        """
        client, container = api

        def boom(*args, **kwargs):
            raise RuntimeError("simulated defect")

        monkeypatch.setattr(container.database, "get_session", boom)

        with caplog.at_level("ERROR"):
            r = client.get(f"/api/v1/submissions/{uuid.uuid4()}/samples")

        assert r.status_code == 500
        # The traceback reached the logs rather than vanishing.
        assert any("simulated defect" in rec.getMessage() or rec.exc_info for rec in caplog.records)

    def test_error_response_does_not_leak_internals(self, api, monkeypatch):
        client, container = api

        def boom(*args, **kwargs):
            raise RuntimeError("secret internal detail /var/db/prod.sqlite")

        monkeypatch.setattr(container.database, "get_session", boom)
        r = client.get(f"/api/v1/submissions/{uuid.uuid4()}/samples")

        assert r.status_code == 500
        assert "secret internal detail" not in r.text
        assert "/var/db/prod.sqlite" not in r.text
