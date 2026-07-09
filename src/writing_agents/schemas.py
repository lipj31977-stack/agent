from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class SourceSnippet:
    source_id: str
    chunk_id: str
    doc_id: str
    file_name: str
    text: str
    page: int = 0
    heading: str = ""
    relevance: float = 0.0


@dataclass(frozen=True)
class ArticleRequest:
    topic: str
    article_type: str = "长文"
    audience: str = "普通读者"
    style: str = "清晰、克制、有依据"
    word_count: int = 2000
    major_characters: list[str] = field(default_factory=list)
    selected_doc_ids: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass(frozen=True)
class OutlineSection:
    title: str
    purpose: str
    key_points: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WritingPlan:
    angle: str
    thesis: str
    outline: list[OutlineSection] = field(default_factory=list)
    research_queries: list[str] = field(default_factory=list)
    character_targets: list[str] = field(default_factory=list)
    illustration_slots: list[str] = field(default_factory=list)
    review_criteria: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ResearchBrief:
    query: str
    key_points: list[str] = field(default_factory=list)
    sources: list[SourceSnippet] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CharacterProfile:
    name: str
    background: str
    timeline: list[str] = field(default_factory=list)
    motivations: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    source_notes: list[SourceSnippet] = field(default_factory=list)
    evidence_gaps: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IllustrationBrief:
    position: str
    purpose: str
    prompt: str
    style: str
    source_basis: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DraftArticle:
    title: str
    summary: str
    body_markdown: str
    citations: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReviewIssue:
    severity: str
    category: str
    message: str
    suggested_fix: str
    route_to: str = "writer"


@dataclass(frozen=True)
class ReviewReport:
    overall_score: int
    issues: list[ReviewIssue] = field(default_factory=list)
    missing_sources: list[str] = field(default_factory=list)
    revision_instructions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WorkflowStep:
    step_id: str
    agent_id: str
    description: str
    required_inputs: list[str]
    expected_outputs: list[str]


@dataclass(frozen=True)
class WorkflowBlueprint:
    request: ArticleRequest
    steps: list[WorkflowStep]
    agent_ids: list[str]


@dataclass(frozen=True)
class UserEvidence:
    evidence_id: str
    text: str
    checkpoint: str
    created_at: str = ""


@dataclass(frozen=True)
class ApprovalDecision:
    action: Literal["approve", "edit", "reject"]
    checkpoint: Literal[
        "plan",
        "profiles",
        "manual_intervention",
    ]
    patches: dict[str, Any] = field(default_factory=dict)
    user_evidence: list[str] = field(default_factory=list)
    feedback: str = ""


@dataclass(frozen=True)
class WorkflowState:
    project_id: str
    status: str
    current_step: str
    approval_checkpoint: str = ""
    rework_count: int = 0
    orchestrator: str = "custom"
    warnings: list[str] = field(default_factory=list)
    error_message: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
