"""Pydantic schemas for API request and response models."""

from backend.schemas.clarification import (
    ClarificationApproveRequest,
    ClarificationResponseRequest,
    ClarificationResponseResult,
    ClarificationSendRequest,
    ClarificationSendResponse,
)
from backend.schemas.common import (
    CapturedEventResult,
    ContactDetails,
    IncomingEventRead,
    LeadSummary,
    NormalizedLead,
)
from backend.schemas.crm import (
    LeadHistoryResponse,
    LeadUpdatePayload,
    LeadWithQualification,
)
from backend.schemas.follow_up import (
    ColdAction,
    FollowUpAIResponse,
    FollowUpExecutionResponse,
    FollowUpMessageRead,
    FollowUpRequest,
    LeadOptOutRequest,
    LeadOptOutResponse,
    MeetingPlatform,
)
from backend.schemas.health import HealthResponse
from backend.schemas.instagram import (
    InstagramContact,
    InstagramSimulatedPayload,
    InstagramWebhookEnvelope,
    InstagramWebhookRequest,
    InstagramWebhookResponse,
    normalize_instagram_payload,
)
from backend.schemas.qualification import (
    ClarifyingQuestionsAIResponse,
    ExtractedContactDetails,
    QualificationExtractionAIResponse,
    QualificationResultRead,
    QualificationRunResponse,
)
from backend.schemas.review import (
    AssignReviewerRequest,
    HandoverPriority,
    HumanReviewRead,
    ManualHandoverRequest,
    ReviewStatus,
    ReviewUpdateRequest,
)
from backend.schemas.scoring import (
    LeadClassification,
    LeadScoreRead,
    LeadScoringResponse,
    RoutingDecision,
    ScoringConfig,
    SignalScore,
)
from backend.schemas.website import WebsiteEnquiryPayload, WebsiteEnquiryResponse

__all__ = [
    "AssignReviewerRequest",
    "CapturedEventResult",
    "ClarificationApproveRequest",
    "ClarificationResponseRequest",
    "ClarificationResponseResult",
    "ClarificationSendRequest",
    "ClarificationSendResponse",
    "ClarifyingQuestionsAIResponse",
    "ColdAction",
    "ContactDetails",
    "ExtractedContactDetails",
    "FollowUpAIResponse",
    "FollowUpExecutionResponse",
    "FollowUpMessageRead",
    "FollowUpRequest",
    "HandoverPriority",
    "HealthResponse",
    "HumanReviewRead",
    "IncomingEventRead",
    "InstagramContact",
    "InstagramSimulatedPayload",
    "InstagramWebhookEnvelope",
    "InstagramWebhookRequest",
    "InstagramWebhookResponse",
    "LeadClassification",
    "LeadHistoryResponse",
    "LeadOptOutRequest",
    "LeadOptOutResponse",
    "LeadScoreRead",
    "LeadScoringResponse",
    "LeadSummary",
    "LeadUpdatePayload",
    "LeadWithQualification",
    "ManualHandoverRequest",
    "MeetingPlatform",
    "NormalizedLead",
    "QualificationExtractionAIResponse",
    "QualificationResultRead",
    "QualificationRunResponse",
    "ReviewStatus",
    "ReviewUpdateRequest",
    "RoutingDecision",
    "ScoringConfig",
    "SignalScore",
    "WebsiteEnquiryPayload",
    "WebsiteEnquiryResponse",
    "normalize_instagram_payload",
]
