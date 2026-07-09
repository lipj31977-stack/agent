from __future__ import annotations

import uuid
from collections import defaultdict

from ..schemas import Claim, ConflictSet, Evidence


def detect_conflicts(claims: list[Claim]) -> list[ConflictSet]:
    grouped: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        grouped[(claim.subject.strip(), claim.predicate.strip())].append(claim)
    conflicts = []
    for (subject, predicate), items in grouped.items():
        values = {item.value.strip().casefold() for item in items}
        if len(values) > 1:
            conflicts.append(
                ConflictSet(
                    conflict_id=uuid.uuid4().hex,
                    subject=subject,
                    predicate=predicate,
                    claims=items,
                )
            )
    return conflicts


def arbitrate_conflict(
    conflict: ConflictSet,
    evidence: list[Evidence],
) -> ConflictSet:
    evidence_map = {item.evidence_id: item for item in evidence}
    scored = []
    for claim in conflict.claims:
        score = sum(
            evidence_map[item].reliability
            for item in claim.evidence_ids
            if item in evidence_map
        )
        scored.append((score, claim))
    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored or scored[0][0] == 0:
        return ConflictSet(
            **{
                **conflict.__dict__,
                "resolution": "证据不足，保留争议。",
                "status": "disputed",
            }
        )
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return ConflictSet(
            **{
                **conflict.__dict__,
                "resolution": "证据强度相同，保留争议。",
                "status": "disputed",
            }
        )
    winner = scored[0][1]
    return ConflictSet(
        **{
            **conflict.__dict__,
            "resolution": (
                f"采用“{winner.value}”，其可验证证据权重更高；"
                "其他说法保留在争议记录中。"
            ),
            "status": "resolved",
        }
    )
