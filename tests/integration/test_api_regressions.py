"""Regression tests for two bugs that failed at runtime but not at import time.

Both survived in main because nothing exercised them: the ingestion crash needed
a sample carrying an A260/A280 reading, and the PUT failure was swallowed by a
broad `except Exception` and re-raised as a generic 500.
"""

from datetime import datetime
from pathlib import Path

import pytest

# Importing the ORM models registers them on SQLModel.metadata before
# create_tables() runs.
import src.infrastructure.persistence.models  # noqa: F401
from src.application.container import Container
from src.presentation.api.v1.routers.submissions import update_submission_metadata
from src.presentation.api.v1.schemas.submission import UpdateSubmissionRequest


@pytest.fixture
def container(test_settings) -> Container:
    """Container backed by a fresh in-memory database with tables created."""
    container = Container(test_settings)
    container.database.create_tables()
    yield container
    container.close()


@pytest.fixture
def fake_pdf(tmp_path) -> Path:
    """A file that exists, since create_from_pdf checks the path before parsing."""
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 not really a pdf")
    return pdf_path


def _stub_pdf_data(pdf_path: Path, samples: list) -> dict:
    """Shape returned by PDFProcessor.process, with caller-supplied samples."""
    return {
        "file_hash": "regression-hash",
        "metadata": {
            "identifier": "REG-001",
            "requester": "Jane Doe",
            "lab": "Genomics Lab",
        },
        "samples": samples,
        "pdf_source": {
            "file_path": str(pdf_path),
            "file_hash": "regression-hash",
            "file_size": 1234,
            "modification_time": datetime(2026, 1, 1),
            "page_count": 2,
        },
    }


@pytest.mark.asyncio
async def test_ingestion_accepts_samples_with_quality_ratio(container, fake_pdf, monkeypatch):
    """A260/A280 readings previously raised TypeError from QualityRatio.

    The value object's field is `value`; the service passed `ratio_260_280`,
    so every sample carrying a ratio blew up the whole ingestion.
    """
    samples = [
        {"name": "S1", "volume_ul": 30.0, "a260_a280": 1.85, "a260_a230": 2.1},
        {"name": "S2", "volume_ul": 25.0, "a260_a280": 1.92},
        {"name": "S3", "volume_ul": 20.0},  # no ratio - must still work
    ]

    async def fake_process(path):
        return _stub_pdf_data(path, samples)

    monkeypatch.setattr(container.pdf_processor, "process", fake_process)

    submission = await container.submission_service.create_from_pdf(
        pdf_path=fake_pdf,
        force=True,
        storage_location="Freezer A",
    )

    assert len(submission.samples) == 3

    with_ratio = [s for s in submission.samples if s.measurements.a260_a280]
    assert len(with_ratio) == 2
    assert with_ratio[0].measurements.a260_a280.value == 1.85
    assert with_ratio[1].measurements.a260_a280.value == 1.92


@pytest.mark.asyncio
async def test_put_submission_metadata_updates_and_persists(container, fake_pdf, monkeypatch):
    """PUT /submissions/{id} returned 500 on every call.

    It imported `get_session` from the database module, but that name is a
    method on Database. The resulting ImportError was caught by the endpoint's
    generic handler and surfaced as an opaque 500.
    """
    async def fake_process(path):
        return _stub_pdf_data(path, [{"name": "S1", "volume_ul": 30.0}])

    monkeypatch.setattr(container.pdf_processor, "process", fake_process)

    submission = await container.submission_service.create_from_pdf(
        pdf_path=fake_pdf,
        force=True,
        storage_location="Freezer A",
    )

    response = await update_submission_metadata(
        str(submission.id),
        UpdateSubmissionRequest(lab="Updated Lab", requester="New Owner"),
        container=container,
    )

    assert response.metadata.lab == "Updated Lab"
    assert response.metadata.requester == "New Owner"

    # And the change actually reached the database, not just the response.
    reloaded = await container.submission_repository.get(submission.id)
    assert reloaded.metadata.lab == "Updated Lab"
