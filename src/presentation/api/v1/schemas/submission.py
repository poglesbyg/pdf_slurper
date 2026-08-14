"""API schemas for submissions."""

from datetime import datetime
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict, model_validator


class SubmissionMetadataResponse(BaseModel):
    """Submission metadata response schema - enhanced with all fields."""
    
    # Basic identification
    identifier: Optional[str] = None
    
    # Service information
    service_requested: Optional[str] = None
    as_of: Optional[str] = None
    expires_on: Optional[str] = None
    request_summary: Optional[str] = None
    forms_text: Optional[str] = None
    
    # Contact information
    requester: Optional[str] = None
    requester_email: Optional[str] = None
    phone: Optional[str] = None
    lab: Optional[str] = None
    pis: Optional[str] = None
    financial_contacts: Optional[str] = None
    
    # Billing
    billing_address: Optional[str] = None
    
    # Sample information
    will_submit_dna_for: Optional[str] = None
    type_of_sample: Optional[str] = None
    human_dna: Optional[str] = None
    source_organism: Optional[str] = None
    sample_buffer: Optional[str] = None
    
    # Legacy compatibility
    organism: Optional[str] = None
    contains_human_dna: Optional[bool] = None
    
    # Storage and tracking
    storage_location: Optional[str] = None
    notes: Optional[str] = None
    
    # Flow Cell and Sequencing Parameters
    flow_cell_type: Optional[str] = None
    genome_size: Optional[str] = None
    coverage_needed: Optional[str] = None
    flow_cells_count: Optional[str] = None
    
    # Bioinformatics and Data Delivery
    basecalling: Optional[str] = None
    file_format: Optional[str] = None
    data_delivery: Optional[str] = None
    
    model_config = ConfigDict(from_attributes=True)


class SubmissionResponse(BaseModel):
    """Submission response schema."""
    
    id: str
    created_at: datetime
    updated_at: datetime
    sample_count: int
    metadata: SubmissionMetadataResponse
    pdf_source: Dict[str, Any]
    
    model_config = ConfigDict(from_attributes=True)


class SubmissionListResponse(BaseModel):
    """Submission list response schema."""
    
    items: List[SubmissionResponse]
    total: int
    offset: int
    limit: int


class CreateSubmissionRequest(BaseModel):
    """Create submission request schema."""
    
    pdf_path: str = Field(..., description="Path to PDF file")
    force: bool = Field(False, description="Force re-import if exists")


class ApplyQCRequest(BaseModel):
    """Apply QC request schema."""
    
    min_concentration: float = Field(10.0, description="Minimum concentration (ng/µL)")
    min_volume: float = Field(20.0, description="Minimum volume (µL)")
    min_ratio: float = Field(1.8, description="Minimum A260/A280 ratio")
    evaluator: Optional[str] = Field(None, description="Person performing QC")


class QCResultResponse(BaseModel):
    """QC result response schema."""
    
    total: int
    passed: int
    warning: int
    failed: int
    skipped: int


class BatchUpdateStatusRequest(BaseModel):
    """Batch update status request schema."""
    
    sample_ids: List[str] = Field(..., description="Sample IDs to update")
    status: str = Field(..., description="New status")
    user: Optional[str] = Field(None, description="User performing update")


class SearchRequest(BaseModel):
    """Search request schema."""
    
    query: Optional[str] = Field(None, description="Search query")
    requester_email: Optional[str] = Field(None, description="Filter by requester email")
    lab: Optional[str] = Field(None, description="Filter by lab")
    start_date: Optional[datetime] = Field(None, description="Start date filter")
    end_date: Optional[datetime] = Field(None, description="End date filter")
    limit: int = Field(100, ge=1, le=1000, description="Maximum results")
    offset: int = Field(0, ge=0, description="Results offset")


class UpdateSubmissionRequest(BaseModel):
    """Update submission request schema."""
    
    identifier: Optional[str] = Field(None, description="Identifier")
    service_requested: Optional[str] = Field(None, description="Service requested")
    requester: Optional[str] = Field(None, description="Requester name")
    requester_email: Optional[str] = Field(None, description="Requester email")
    lab: Optional[str] = Field(None, description="Laboratory")
    organism: Optional[str] = Field(None, description="Organism")
    storage_location: Optional[str] = Field(None, description="Storage location")


class SampleResponse(BaseModel):
    """Sample response schema."""
    
    id: str
    submission_id: str
    name: Optional[str] = None
    volume_ul: Optional[float] = None
    qubit_ng_per_ul: Optional[float] = None
    nanodrop_ng_per_ul: Optional[float] = None
    a260_a280: Optional[float] = None
    a260_a230: Optional[float] = None
    status: Optional[str] = Field(default="received")
    qc_status: Optional[str] = Field(default="pending")
    notes: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class UpdateSampleRequest(BaseModel):
    """Update sample request schema."""
    
    volume_ul: Optional[float] = None
    qubit_ng_per_ul: Optional[float] = None
    nanodrop_ng_per_ul: Optional[float] = None
    a260_a280: Optional[float] = None
    a260_a230: Optional[float] = None
    status: Optional[str] = None


class SampleListResponse(BaseModel):
    """Sample list response schema."""
    
    items: List[SampleResponse]
    total: int
    offset: int
    limit: int


class StatisticsResponse(BaseModel):
    """Statistics response schema."""
    
    total_submissions: int = 0
    total_samples: int = 0
    passed_samples: int = 0
    failed_samples: int = 0
    pending_samples: int = 0
    average_quality: Optional[float] = None

    # Fields populated by the statistics endpoint. Without these declared,
    # Pydantic silently drops them and the endpoint returns only the counts.
    workflow_status: Optional[Dict[str, int]] = None
    qc_status: Optional[Dict[str, int]] = None
    average_concentration: Optional[float] = None
    average_volume: Optional[float] = None
    average_quality_score: Optional[float] = None
    samples_with_location: Optional[int] = None
    samples_processed: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _derive_flat_qc_counts(self) -> "StatisticsResponse":
        """Fill the flat QC counts from the qc_status breakdown.

        The dashboard reads passed_samples/failed_samples directly, but every
        producer of this schema supplies the counts nested under qc_status.
        Deriving here means neither endpoint can forget the mapping and leave
        the dashboard rendering zeros.

        Both producers normalize to the same keys: the repository maps
        pass/fail -> passed/failed, and QCStatus already uses those values.
        """
        if self.qc_status:
            self.passed_samples = self.qc_status.get("passed", 0)
            self.failed_samples = self.qc_status.get("failed", 0)
            self.pending_samples = self.qc_status.get("pending", 0)
        return self


class SampleRequest(BaseModel):
    """Sample request schema for creating new samples."""
    
    name: str = Field(..., description="Sample name")
    volume_ul: Optional[float] = Field(None, description="Volume in microliters")
    qubit_ng_per_ul: Optional[float] = Field(None, description="Qubit concentration")
    nanodrop_ng_per_ul: Optional[float] = Field(None, description="Nanodrop concentration")
    a260_a280: Optional[float] = Field(None, description="A260/A280 ratio")
    a260_a230: Optional[float] = Field(None, description="A260/A230 ratio")
    status: Optional[str] = Field("received", description="Sample status")
    notes: Optional[str] = Field(None, description="Free-text notes")
