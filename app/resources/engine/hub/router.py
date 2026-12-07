"""DearSoft Skills Engine - Zero-Token Skill-First Router.

Resolves any user task locally against the DearSoft Skills Hub (0 LLM tokens)
before calling any external AI provider:
  1. local_skill          -> strong match found; execute with local skill/scripts (0 provider tokens)
  2. provider_with_skills -> partial match; pass matched skills as compact context to provider
  3. provider_needed      -> no local match; use provider, then auto-capture result via upsert_skill
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

from .core import SkillsHub, Skill


_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "to", "of",
    "in", "on", "at", "for", "with", "and", "or", "but", "not", "this",
    "that", "it", "my", "our", "your", "i", "we", "you", "do", "does",
    "can", "how", "what", "when", "where", "why", "please", "help", "me",
    "koro", "korbe", "kore", "chai", "ami", "tumi", "er", "ke", "o", "ar",
}


def _tokenize(text: str) -> List[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in tokens if len(t) > 1 and t not in _STOPWORDS]


@dataclass
class MatchedSkill:
    name: str
    category: str
    description: str
    score: float
    scripts: List[str] = field(default_factory=list)
    references: List[str] = field(default_factory=list)
    instructions: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RouteDecision:
    query: str
    mode: str  # "local_skill" | "provider_with_skills" | "provider_needed"
    token_cost_estimate: str  # "zero" | "minimal" | "provider"
    auto_capture: bool
    matched_skills: List[MatchedSkill] = field(default_factory=list)
    next_step: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "mode": self.mode,
            "token_cost_estimate": self.token_cost_estimate,
            "auto_capture": self.auto_capture,
            "next_step": self.next_step,
            "matched_skills": [m.to_dict() for m in self.matched_skills],
        }


def _score_skill(query_lower: str, query_tokens: List[str], skill: Skill) -> float:
    score = 0.0
    name_lower = skill.name.lower()

    # Exact skill name or slug phrase in query
    if name_lower in query_lower or name_lower.replace("-", " ") in query_lower:
        score += 10.0

    name_tokens = set(_tokenize(skill.name))
    desc_tokens = set(_tokenize(skill.description))
    cat_tokens = set(_tokenize(skill.category))
    body_tokens = set(_tokenize(skill.instructions[:1500]))

    for tok in query_tokens:
        if tok in name_tokens:
            score += 3.0
        elif any(tok in nt for nt in name_tokens):
            score += 1.5
        if tok in desc_tokens:
            score += 1.5
        if tok in cat_tokens:
            score += 1.0
        if tok in body_tokens:
            score += 0.4

    if score > 0 and skill.scripts:
        score += 1.5

    return round(score, 2)


def resolve_task(
    query: str,
    hub: Optional[SkillsHub] = None,
    top_k: int = 3,
) -> RouteDecision:
    """Resolve a task locally against SkillsHub with zero LLM tokens."""
    if hub is None:
        hub = SkillsHub()

    query_lower = query.lower().strip()
    query_tokens = _tokenize(query)

    scored: List[tuple[float, Skill]] = []
    for skill in hub.list_skills():
        s = _score_skill(query_lower, query_tokens, skill)
        if s > 0:
            scored.append((s, skill))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]

    matched = [
        MatchedSkill(
            name=sk.name,
            category=sk.category,
            description=sk.description,
            score=sc,
            scripts=list(sk.scripts),
            references=list(sk.references),
            instructions=sk.instructions,
        )
        for sc, sk in top
    ]

    best_score = top[0][0] if top else 0.0

    if best_score >= 4.0:
        return RouteDecision(
            query=query,
            mode="local_skill",
            token_cost_estimate="zero",
            auto_capture=False,
            matched_skills=matched,
            next_step=(
                f"Use local skill '{matched[0].name}' directly (0 provider tokens needed for discovery). "
                "If improved during work, call upsert_skill to update in place."
            ),
        )
    elif best_score >= 1.5:
        return RouteDecision(
            query=query,
            mode="provider_with_skills",
            token_cost_estimate="minimal",
            auto_capture=True,
            matched_skills=matched,
            next_step=(
                f"Partial local match ({', '.join(m.name for m in matched)}). "
                "Use provider with these skills as context, then auto-upsert any new/improved skill."
            ),
        )
    else:
        return RouteDecision(
            query=query,
            mode="provider_needed",
            token_cost_estimate="provider",
            auto_capture=True,
            matched_skills=[],
            next_step=(
                "No local skill matched. Use provider to solve the task, then immediately "
                "call upsert_skill / dearsoft-skills ingest to store the new skill."
            ),
        )
