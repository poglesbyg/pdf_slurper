"""Regression tests for API schema fields that were silently dropped.

Pydantic's default `extra="ignore"` means a field the endpoint passes but the
schema does not declare vanishes without raising, so these bugs were invisible
until mypy was able to run. Each test below fails if a field is undeclared again.
"""

from datetime import datetime

from src.presentation.api.v1.schemas.submission import (
    SampleRequest,
    SampleResponse,
    StatisticsResponse,
)


class TestSampleRequestNotes:
    """SampleRequest.notes was missing while the endpoints read request.notes."""

    def test_notes_is_declared_and_round_trips(self):
        request = SampleRequest(name="S1", notes="handle with care")
        # Previously raised AttributeError: 'SampleRequest' object has no attribute 'notes'
        assert request.notes == "handle with care"

    def test_notes_defaults_to_none(self):
        assert SampleRequest(name="S1").notes is None


class TestSampleResponseFields:
    """SampleResponse dropped notes/created_at/updated_at passed by the router."""

    def test_notes_and_timestamps_survive(self):
        now = datetime(2026, 1, 2, 3, 4, 5)
        response = SampleResponse(
            id="sample_1",
            submission_id="sub_1",
            notes="qc note",
            created_at=now,
            updated_at=now,
        )
        dumped = response.model_dump()

        assert dumped["notes"] == "qc note"
        assert dumped["created_at"] == now
        assert dumped["updated_at"] == now


class TestStatisticsResponseFields:
    """StatisticsResponse declared none of the fields /statistics actually sends."""

    def test_endpoint_payload_survives_validation(self):
        # Mirrors exactly what the statistics endpoint passes.
        response = StatisticsResponse(
            total_submissions=3,
            total_samples=120,
            workflow_status={"received": 3},
            qc_status={"passed": 100, "failed": 20},
            average_concentration=42.5,
            average_volume=30.0,
            average_quality_score=83.3,
            samples_with_location=110,
            samples_processed=5,
        )
        dumped = response.model_dump()

        # The dashboard reads qc_status and average_quality_score specifically.
        assert dumped["qc_status"] == {"passed": 100, "failed": 20}
        assert dumped["average_quality_score"] == 83.3
        assert dumped["workflow_status"] == {"received": 3}
        assert dumped["average_concentration"] == 42.5
        assert dumped["average_volume"] == 30.0
        assert dumped["samples_with_location"] == 110
        assert dumped["samples_processed"] == 5

    def test_flat_counts_are_derived_from_qc_status(self):
        """The dashboard's Passed/Failed tiles read the flat counts.

        Producers only supply the nested qc_status breakdown, so without the
        derivation these stay 0 and the dashboard renders zeros forever.
        """
        response = StatisticsResponse(
            total_samples=11,
            qc_status={"passed": 5, "failed": 2, "warning": 1, "pending": 3},
        )

        assert response.passed_samples == 5
        assert response.failed_samples == 2
        assert response.pending_samples == 3

    def test_missing_qc_status_leaves_counts_at_zero(self):
        response = StatisticsResponse(total_submissions=1)

        assert response.passed_samples == 0
        assert response.failed_samples == 0
        assert response.pending_samples == 0

    def test_partial_qc_status_defaults_absent_keys(self):
        response = StatisticsResponse(qc_status={"pending": 7})

        assert response.pending_samples == 7
        assert response.passed_samples == 0
        assert response.failed_samples == 0
