# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Rank normalized Creator resource catalogs using shared lexical evidence."""

import re
import unicodedata
from typing import Any

from rapidfuzz import fuzz

from contracts.constants.constants import MANAGED_KNOWLEDGE_TOOL_NAMES as MANAGED_KNOWLEDGE_NAMES
from contracts.nl2agent_resource_tools import ResourceCandidate, ResourceRequirement, ResourceSearchOutput

MAX_BINDING_CANDIDATES = 12
STRONG_RESOURCE_SCORE = 0.65
MINIMUM_RESOURCE_SCORE = 0.50


def _normalize_search_text(value: Any) -> str:
    """Normalize catalog text before fuzzy matching."""

    if value is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value)).casefold().strip()
    return re.sub(r"\s+", " ", normalized)


def _resource_text_variants(value: Any) -> tuple[str, str]:
    normalized = _normalize_search_text(value)
    normalized = re.sub(r"[_\-/\.:]+", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized, normalized.replace(" ", "")


def _resource_similarity(left: Any, right: Any) -> float:
    """Measure how much of the query a declaration supports, without a word list."""
    left_normalized, left_compact = _resource_text_variants(left)
    right_normalized, right_compact = _resource_text_variants(right)
    if not left_normalized or not right_normalized:
        return 0.0
    has_han = bool(re.search(r"[\u3400-\u9fff]", left_normalized))
    if has_han and not re.search(r"[a-z0-9]", left_normalized):
        # Unsegmented text needs whole-query alignment rather than word subsets.
        alignment = fuzz.partial_ratio(left_compact, right_compact) / 100
        for phrase in re.split(r"[。；;：:\n.!?]", _normalize_search_text(right)):
            _, compact = _resource_text_variants(phrase)
            if compact:
                alignment = max(alignment, fuzz.ratio(left_compact, compact) / 100)
        query_chars = set(re.findall(r"[\u3400-\u9fff]", left_normalized))
        document_chars = set(re.findall(r"[\u3400-\u9fff]", right_normalized))
        coverage = len(query_chars & document_chars) / len(query_chars)
        return max(coverage ** 2, alignment ** 1.5 * min(1.0, len(right_compact) / len(left_compact)))
    pattern = r"[a-z0-9]+|[\u3400-\u9fff]" if has_han else r"[^\W_]+"
    query_words = set(re.findall(pattern, left_normalized))
    document_words = set(re.findall(pattern, right_normalized))
    if not query_words or not document_words:
        return 0.0

    def matches(word: str) -> bool:
        return any(word == other or (
            min(len(word), len(other)) >= 3 and (
                word.startswith(other) or other.startswith(word)
                or fuzz.ratio(word, other) >= 85
            )
        ) for other in document_words)

    if has_han:
        coverage = sum(len(word) for word in query_words if matches(word)) / sum(map(len, query_words))
    else:
        coverage = sum(matches(word) for word in query_words) / len(query_words)
    # Missing actions count as much as long object names in word-based queries.
    return coverage ** 2


def _resource_name_similarity(query: Any, name: Any) -> float:
    """Accept complete identifier variants and small typos, not token subsets."""
    query_normalized, query_compact = _resource_text_variants(query)
    name_normalized, name_compact = _resource_text_variants(name)
    if not query_compact or not name_compact:
        return 0.0
    score = fuzz.ratio(query_compact, name_compact) / 100
    if query_compact == name_compact:
        return 1.0
    query_parts, name_parts = query_normalized.split(), name_normalized.split()
    complete = len(query_parts) == len(name_parts) and all(
        word == other or (min(len(word), len(other)) >= 4 and fuzz.ratio(word, other) >= 80)
        for word, other in zip(query_parts, name_parts)
    )
    return score if complete and score >= .85 else min(.49, score)


def _score_resource_requirement(
    requirement: ResourceRequirement,
    resource: dict[str, Any],
) -> float:
    terms: list[str] = []
    seen: set[str] = set()
    for raw_term in [requirement.query, *requirement.search_terms]:
        normalized, _ = _resource_text_variants(raw_term)
        if normalized and normalized not in seen:
            seen.add(normalized)
            terms.append(raw_term)

    term_scores: list[float] = []
    for term in terms:
        term_scores.append(max(
            max((_resource_name_similarity(term, value) for value in resource["names"]), default=0),
            _resource_similarity(term, "\n".join(resource["descriptions"])) * 0.95,
        ))
    top_scores = sorted(term_scores, reverse=True)[:3]
    capability_score = (
        0.65 * max(top_scores, default=0)
        + 0.35 * (sum(top_scores) / len(top_scores) if top_scores else 0)
    )
    name_terms = (
        [requirement.resource_name_hint]
        if requirement.resource_name_hint
        else terms
    )
    name_score = max(
        (
            _resource_name_similarity(term, name)
            for term in name_terms
            for name in resource["names"]
        ),
        default=0,
    )
    if requirement.resource_name_hint:
        _, hint = _resource_text_variants(requirement.resource_name_hint)
        if hint and any(hint in _resource_text_variants(name)[1] for name in resource["names"]):
            name_score = 1.0
    installed_bonus = 0.03 if resource.get("installed") else 0.0
    quality_bonus = 0.02 * max(
        0.0, min(1.0, float(resource.get("quality") or 0.0))
    )
    if requirement.resource_name_hint:
        score = (
            0.65 * capability_score
            + 0.30 * name_score
        )
    else:
        score = (
            0.82 * capability_score
            + 0.13 * name_score
        )
    # Ranking preferences cannot turn weak relevance into a qualified match.
    if score < MINIMUM_RESOURCE_SCORE:
        return score
    score += installed_bonus + quality_bonus
    # Explicit resource hints retain the existing name-matching precedence.
    if not requirement.resource_name_hint and MANAGED_KNOWLEDGE_NAMES.intersection(resource["names"]):
        score += 0.02
    return min(1.0, score)


def _rank_resource_catalog(
    *,
    requirements: list[ResourceRequirement],
    catalog: list[dict[str, Any]],
) -> ResourceSearchOutput:
    """Rank one normalized catalog and return a compact coverage set."""

    scored: list[dict[str, Any]] = []
    strong_requirement_ids: set[str] = set()
    for resource in catalog:
        relationships = {
            requirement.requirement_id: _score_resource_requirement(
                requirement, resource
            )
            for requirement in requirements
        }
        matched_ids = [
            requirement.requirement_id
            for requirement in requirements
            if relationships[requirement.requirement_id]
            >= MINIMUM_RESOURCE_SCORE
        ]
        if not matched_ids:
            continue
        strong_ids = {
            requirement_id
            for requirement_id, score in relationships.items()
            if score >= STRONG_RESOURCE_SCORE
        }
        strong_requirement_ids.update(strong_ids)
        candidate_score = min(
            1.0,
            max(relationships[requirement_id] for requirement_id in matched_ids)
            + 0.01 * max(0, len(strong_ids) - 1),
        )
        candidate = ResourceCandidate(
            candidate_ref=resource["candidate_ref"],
            resource_type=resource["resource_type"],
            source=resource["source"],
            name=resource["name"],
            description=resource["description"],
            requirement_ids=matched_ids,
            score=round(candidate_score, 4),
            knowledge_queries=list(dict.fromkeys(
                text for requirement in requirements if requirement.requirement_id in matched_ids
                for text in [requirement.query, requirement.resource_name_hint, *requirement.search_terms] if text
            ))[:32] if MANAGED_KNOWLEDGE_NAMES.intersection(resource.get("names", [])) else [],
        )
        scored.append({
            "candidate": candidate,
            "relationships": relationships,
            "strong_ids": strong_ids,
        })

    selected: list[dict[str, Any]] = []
    selected_refs: set[str] = set()
    remaining = {requirement.requirement_id for requirement in requirements}
    while remaining:
        choices = [item for item in scored if item["strong_ids"] & remaining]
        if not choices:
            break
        choices.sort(key=lambda item: (
            -len(item["strong_ids"] & remaining),
            -item["candidate"].score,
            item["candidate"].candidate_ref,
        ))
        chosen = choices[0]
        selected.append(chosen)
        selected_refs.add(chosen["candidate"].candidate_ref)
        remaining -= chosen["strong_ids"]

    for requirement in requirements:
        alternatives = [
            item
            for item in scored
            if item["candidate"].candidate_ref not in selected_refs
            and item["relationships"][requirement.requirement_id]
            >= MINIMUM_RESOURCE_SCORE
        ]
        alternatives.sort(key=lambda item: (
            -item["relationships"][requirement.requirement_id],
            -item["candidate"].score,
            item["candidate"].candidate_ref,
        ))
        for item in alternatives[:2]:
            if len(selected) >= MAX_BINDING_CANDIDATES:
                break
            selected.append(item)
            selected_refs.add(item["candidate"].candidate_ref)

    uncovered = [
        requirement.requirement_id
        for requirement in requirements
        if requirement.requirement_id not in strong_requirement_ids
    ]
    return ResourceSearchOutput(
        candidates=[
            item["candidate"]
            for item in selected[:MAX_BINDING_CANDIDATES]
        ],
        uncovered_requirement_ids=uncovered,
    )
