"""
apps/api/app/studio
===================
Studio artifact schemas, reducers, and podcast generation pipeline.
"""
from app.studio.reducers import (
    ExecutiveSummaryArtifact,
    ExecutiveSummaryReducer,
    ExecutiveSummaryTheme,
    FAQArtifact,
    FAQItem,
    FAQReducer,
    SourceAttribution,
    StudyGuideArtifact,
    StudyGuideConcept,
    StudyGuideEssayPrompt,
    StudyGuideGlossaryTerm,
    StudyGuideQuizQuestion,
    StudyGuideReducer,
    TimelineArtifact,
    TimelineEra,
    TimelineEvent,
    TimelineReducer,
)

__all__ = [
    "ExecutiveSummaryArtifact",
    "ExecutiveSummaryReducer",
    "ExecutiveSummaryTheme",
    "FAQArtifact",
    "FAQItem",
    "FAQReducer",
    "SourceAttribution",
    "StudyGuideArtifact",
    "StudyGuideConcept",
    "StudyGuideEssayPrompt",
    "StudyGuideGlossaryTerm",
    "StudyGuideQuizQuestion",
    "StudyGuideReducer",
    "TimelineArtifact",
    "TimelineEra",
    "TimelineEvent",
    "TimelineReducer",
]
