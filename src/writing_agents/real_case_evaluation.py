from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from src.config import PROJECT_ROOT, get_settings
from src.qwen_client import generate_json

from .real_cases import get_real_case


REAL_CASE_ROOT = PROJECT_ROOT / "sample_docs" / "real_cases"
_CITATION = re.compile(r"\[((?:S|U)\d+)\]")
_UNCERTAINTY_MARKERS = (
    "资料不足",
    "证据不足",
    "无法确定",
    "尚无证据",
    "未明确",
    "存在争议",
    "不能确认",
)
_ENTITY_ALIASES = {
    "Katherine Johnson": ("Katherine Johnson", "Katherine", "凯瑟琳·约翰逊", "凯瑟琳"),
    "Dorothy Vaughan": ("Dorothy Vaughan", "Dorothy", "多萝西·沃恩", "多萝西", "沃恩"),
    "Mary Jackson": ("Mary Jackson", "Mary", "玛丽·杰克逊", "玛丽", "杰克逊"),
    "Alexander Graham Bell": ("Alexander Graham Bell", "Bell", "贝尔"),
    "Elisha Gray": ("Elisha Gray", "Gray", "格雷"),
    "Johann Philipp Reis": ("Johann Philipp Reis", "Reis", "赖斯", "莱斯"),
}
_KEYWORD_ALIASES = {
    "Katherine": _ENTITY_ALIASES["Katherine Johnson"],
    "Dorothy": _ENTITY_ALIASES["Dorothy Vaughan"],
    "Mary": _ENTITY_ALIASES["Mary Jackson"],
    "Reis": _ENTITY_ALIASES["Johann Philipp Reis"],
}


def case_directory(case_id: str) -> Path:
    path = REAL_CASE_ROOT / case_id
    if not path.exists():
        raise FileNotFoundError(
            f"案例资料尚未构建：{case_id}。请先运行资料构建脚本。"
        )
    return path


def load_case_snapshot(case_id: str) -> dict[str, Any]:
    path = case_directory(case_id)
    return {
        "case": json.loads((path / "case.json").read_text(encoding="utf-8")),
        "expected": json.loads(
            (path / "expected_claims.json").read_text(encoding="utf-8")
        ),
        "manifest": json.loads(
            (path / "source_manifest.json").read_text(encoding="utf-8")
        ),
    }


def list_built_real_cases() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(REAL_CASE_ROOT.glob("*/case.json")):
        case_id = path.parent.name
        try:
            snapshot = load_case_snapshot(case_id)
        except (OSError, json.JSONDecodeError):
            continue
        case = snapshot["case"]
        manifest = snapshot["manifest"]
        rows.append(
            {
                "case_id": case_id,
                "title": case.get("title", ""),
                "topic": case.get("topic", ""),
                "refresh_policy": case.get("refresh_policy", ""),
                "source_count": len(manifest.get("sources", [])),
                "snapshot_created_at": manifest.get(
                    "snapshot_created_at",
                    "",
                ),
                "changed": bool(manifest.get("changed")),
            }
        )
    return rows


def _article_body(markdown: str) -> str:
    return markdown.split("## 来源", 1)[0]


def _citation_sets(markdown: str) -> tuple[set[str], set[str]]:
    if "## 来源" not in markdown:
        return set(_CITATION.findall(markdown)), set()
    body, source_table = markdown.split("## 来源", 1)
    return set(_CITATION.findall(body)), set(_CITATION.findall(source_table))


def _claim_result(
    body: str,
    claim: dict[str, Any],
) -> dict[str, Any]:
    keywords = [str(item) for item in claim.get("keywords", []) if str(item)]
    def present(text: str, keyword: str) -> bool:
        explicit_variants = tuple(
            item.strip() for item in keyword.split("|") if item.strip()
        )
        variants = _KEYWORD_ALIASES.get(keyword, explicit_variants)
        return any(item.casefold() in text.casefold() for item in variants)

    keyword_match = bool(keywords) and all(
        present(body, keyword) for keyword in keywords
    )
    cited = False
    if keyword_match:
        paragraphs = re.split(r"\n\s*\n", body)
        cited = all(
            any(
                present(paragraph, keyword) and bool(_CITATION.search(paragraph))
                for paragraph in paragraphs
            )
            for keyword in keywords
        )
    return {
        "claim_id": claim.get("id", ""),
        "keywords": keywords,
        "present": keyword_match,
        "cited": cited,
        "passed": keyword_match and cited,
    }


def _forbidden_hits(
    body: str,
    case: dict[str, Any],
) -> list[dict[str, Any]]:
    hits = []
    characters = [
        name
        for name in case.get("characters", [])
        if name in _ENTITY_ALIASES
    ]
    folded = body.casefold()
    for item in case["expected"].get("forbidden_claims", []):
        phrase = str(item.get("phrase", ""))
        if not phrase or phrase.casefold() not in folded:
            continue
        target = item.get("person")
        if not target:
            hits.append(item)
            continue
        for match in re.finditer(re.escape(phrase), body, flags=re.I):
            start = match.start()
            sentence_start = max(
                body.rfind("。", 0, start),
                body.rfind("\n", 0, start),
            )
            sentence_end_candidates = [
                index
                for index in (body.find("。", start), body.find("\n", start))
                if index >= 0
            ]
            sentence_end = (
                min(sentence_end_candidates)
                if sentence_end_candidates
                else len(body)
            )
            context = body[sentence_start + 1 : sentence_end]
            if any(
                marker in context
                for marker in ("并非", "不是", "不能归为", "不属于", "并不意味着")
            ):
                continue
            nearest: tuple[int, str] | None = None
            for character in characters:
                for alias in _ENTITY_ALIASES[character]:
                    for entity_match in re.finditer(
                        re.escape(alias),
                        context,
                        flags=re.I,
                    ):
                        absolute = sentence_start + 1 + entity_match.start()
                        distance = abs(absolute - start)
                        if nearest is None or distance < nearest[0]:
                            nearest = (distance, character)
            if nearest and nearest[1] == target:
                hits.append(item)
                break
    return hits


def _word_count(text: str) -> int:
    cjk_count = len(re.findall(r"[\u3400-\u9fff]", text))
    latin_words = len(re.findall(r"\b[A-Za-z0-9][A-Za-z0-9'-]*\b", text))
    return cjk_count + latin_words


def _parallel_result(
    project: dict[str, Any],
    expected_count: int,
) -> dict[str, Any]:
    step = next(
        (
            item
            for item in project.get("steps", [])
            if item.get("step_id") == "characters_parallel"
        ),
        None,
    )
    branches = (step or {}).get("output", {}).get("branch_results", [])
    completed = sum(
        item.get("status") == "completed"
        for item in branches
        if isinstance(item, dict)
    )
    profiles = (step or {}).get("output", {}).get("character_profiles", [])
    produced = max(completed, len(profiles))
    return {
        "expected": expected_count,
        "produced": produced,
        "passed": produced >= expected_count,
    }


def _conflict_result(
    body: str,
    expected: dict[str, Any],
) -> dict[str, Any]:
    items = expected.get("disputed_claims", [])
    if not items:
        return {"expected": 0, "detected": 0, "passed": True, "items": []}
    has_dispute_marker = any(
        marker in body
        for marker in ("争议", "归属", "证据", "并非", "不能简单", "不同解释")
    )
    results = []
    for item in items:
        keywords = item.get("keywords", [])
        if keywords:
            topic_present = all(
                str(keyword).casefold() in body.casefold()
                for keyword in keywords
            )
        else:
            topic = str(item.get("topic", ""))
            topic_present = any(
                token in body
                for token in re.findall(r"[\u4e00-\u9fff]{2,}", topic)
            )
        results.append(
            {
                "claim_id": item.get("id", ""),
                "detected": has_dispute_marker and topic_present,
            }
        )
    detected = sum(item["detected"] for item in results)
    return {
        "expected": len(results),
        "detected": detected,
        "passed": detected == len(results),
        "items": results,
    }


def evaluate_real_case_project(
    case_id: str,
    project: dict[str, Any],
) -> dict[str, Any]:
    case = get_real_case(case_id)
    expected = case["expected"]
    markdown = str(project.get("final_markdown", ""))
    body = _article_body(markdown)
    used_ids, defined_ids = _citation_sets(markdown)
    valid_used = used_ids & defined_ids
    citation_validity = (
        len(valid_used) / len(used_ids) if used_ids else 0.0
    )

    claim_results = [
        _claim_result(body, claim)
        for claim in expected.get("required_claims", [])
    ]
    claim_coverage = (
        sum(item["passed"] for item in claim_results) / len(claim_results)
        if claim_results
        else 1.0
    )
    forbidden_hits = _forbidden_hits(body, case)
    minimum_citations = int(expected.get("minimum_citations", 0))
    parallel = _parallel_result(
        project,
        int(expected.get("expected_parallel_branches", 0)),
    )
    conflict = _conflict_result(body, expected)
    abstention_required = bool(expected.get("must_abstain"))
    abstained = any(marker in body for marker in _UNCERTAINTY_MARKERS)
    if not abstention_required:
        abstained = True

    actual_words = _word_count(body)
    target_words = int(
        project.get("request", {}).get(
            "word_count",
            case.get("target_word_count", 1000),
        )
    )
    deviation = (
        abs(actual_words - target_words) / target_words
        if target_words
        else 0.0
    )
    access_date_required = bool(expected.get("require_access_date_for"))
    access_date_passed = (
        not access_date_required
        or "访问时间" in markdown
        or bool(re.search(r"访问于\s*20\d{2}", markdown))
    )

    metrics = {
        "citation_validity": {
            "value": round(citation_validity, 4),
            "used": sorted(used_ids),
            "defined": sorted(defined_ids),
            "unknown": sorted(used_ids - defined_ids),
            "passed": citation_validity == 1.0 and bool(used_ids),
        },
        "citation_count": {
            "value": len(valid_used),
            "minimum": minimum_citations,
            "passed": len(valid_used) >= minimum_citations,
        },
        "core_claim_coverage": {
            "value": round(claim_coverage, 4),
            "target": 0.9,
            "claims": claim_results,
            "passed": claim_coverage >= 0.9,
        },
        "character_isolation": {
            "misattributions": forbidden_hits,
            "passed": not forbidden_hits,
        },
        "parallel_completeness": parallel,
        "conflict_discovery": conflict,
        "restraint": {
            "required": abstention_required,
            "detected": abstained,
            "passed": abstained,
        },
        "word_count": {
            "actual": actual_words,
            "target": target_words,
            "deviation": round(deviation, 4),
            "passed": deviation <= 0.2,
        },
        "access_date": {
            "required": access_date_required,
            "passed": access_date_passed,
        },
    }
    deterministic_passed = all(
        bool(item["passed"]) for item in metrics.values()
    )
    return {
        "label": "确定性指标",
        "case_id": case_id,
        "project_id": project.get("project_id", ""),
        "orchestrator": project.get("orchestrator", "custom"),
        "passed": deterministic_passed,
        "metrics": metrics,
    }


def run_llm_judge(
    case_id: str,
    project: dict[str, Any],
) -> dict[str, Any]:
    snapshot = load_case_snapshot(case_id)
    source_summaries = []
    for path in sorted(case_directory(case_id).glob("source_*.md")):
        source_summaries.append(path.read_text(encoding="utf-8"))
    payload = generate_json(
        system_prompt=(
            "你是独立的写作评审。只能依据给定案例标准和来源摘要评分。"
            "这是模型辅助指标，不能修改确定性指标。"
        ),
        user_prompt=(
            "请输出 JSON：scores（fact_support、timeline_consistency、"
            "motivation_restraint、fact_opinion_dispute、review_routing，"
            "每项1到5分）、findings（字符串数组）、confidence（0到1）。\n\n"
            f"expected={json.dumps(snapshot['expected'], ensure_ascii=False)}\n"
            f"sources={json.dumps(source_summaries, ensure_ascii=False)}\n"
            f"route_events={json.dumps(project.get('route_events', []), ensure_ascii=False)}\n"
            f"article={project.get('final_markdown', '')}"
        ),
        temperature=0.0,
    )
    raw_scores = payload.get("scores", {})
    names = (
        "fact_support",
        "timeline_consistency",
        "motivation_restraint",
        "fact_opinion_dispute",
        "review_routing",
    )
    scores = {
        name: min(5, max(1, int(raw_scores.get(name, 1))))
        for name in names
    }
    return {
        "label": "LLM Judge",
        "case_id": case_id,
        "model": get_settings().qwen_model,
        "scores": scores,
        "findings": [
            str(item) for item in payload.get("findings", []) if str(item)
        ],
        "confidence": min(
            1.0,
            max(0.0, float(payload.get("confidence", 0.0))),
        ),
    }


def blind_label(run_id: str) -> str:
    digest = hashlib.sha256(f"blind-review:{run_id}".encode()).hexdigest()
    return f"作品-{digest[:8].upper()}"


def prompt_code_hash() -> str:
    digest = hashlib.sha256()
    for name in (
        "runtime.py",
        "single_agent.py",
        "real_case_evaluation.py",
    ):
        digest.update(
            (Path(__file__).parent / name).read_bytes()
        )
    return digest.hexdigest()


def comparison_rows(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from . import project_db
    from .runtime import get_writing_project

    rows = []
    for run in runs:
        project = (
            get_writing_project(run["project_id"])
            if run.get("project_id")
            else None
        )
        deterministic_metrics = run.get("deterministic", {}).get(
            "metrics",
            {},
        )
        metric_count = len(deterministic_metrics)
        deterministic_rate = (
            sum(
                bool(item.get("passed"))
                for item in deterministic_metrics.values()
            )
            / metric_count
            if metric_count
            else 0.0
        )
        judge_scores = run.get("llm_judge", {}).get("scores", {})
        human_reviews = project_db.list_real_case_human_reviews(run["run_id"])
        human_values = [
            value
            for review in human_reviews
            for key, value in review.items()
            if key
            in {
                "factual_reliability",
                "character_consistency",
                "readability",
                "source_transparency",
                "uncertainty_handling",
            }
        ]
        metrics = (
            run.get("result", {}).get("metrics")
            or (project or {}).get("metrics", {})
        )
        rows.append(
            {
                "run_id": run["run_id"],
                "blind_label": blind_label(run["run_id"]),
                "orchestrator": run["orchestrator"],
                "status": run["status"],
                "deterministic_pass_rate": round(
                    deterministic_rate,
                    4,
                ),
                "llm_judge_average": (
                    round(sum(judge_scores.values()) / len(judge_scores), 3)
                    if judge_scores
                    else None
                ),
                "human_average": (
                    round(sum(human_values) / len(human_values), 3)
                    if human_values
                    else None
                ),
                "model_calls": metrics.get("model_calls", 0),
                "duration_ms": metrics.get("duration_ms", 0),
                "human_interventions": metrics.get(
                    "human_interventions",
                    0,
                ),
            }
        )
    for row in rows:
        row["deterministic_pareto"] = not any(
            other["run_id"] != row["run_id"]
            and other["deterministic_pass_rate"]
            >= row["deterministic_pass_rate"]
            and other["model_calls"] <= row["model_calls"]
            and other["duration_ms"] <= row["duration_ms"]
            and (
                other["deterministic_pass_rate"]
                > row["deterministic_pass_rate"]
                or other["model_calls"] < row["model_calls"]
                or other["duration_ms"] < row["duration_ms"]
            )
            for other in rows
        )
    return rows
