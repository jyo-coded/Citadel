"""Defaults seeded into every new event. Organizers can edit all of them."""

from __future__ import annotations

from typing import Any

LLM_FIT_ANCHORS = [
    "Little or no relation to the problem statement, or no working code.",
    "Partially addresses the problem; major parts are missing or stubbed.",
    "Addresses the core problem with notable gaps or rough edges.",
    "A solid, mostly complete solution to the stated problem.",
    "A complete, well-rounded solution that goes beyond the brief.",
]

LLM_DEPTH_ANCHORS = [
    "Trivial code: templates, static pages or copied snippets.",
    "Simple CRUD or glue code with little original logic.",
    "Some non-trivial logic, integrations or data handling.",
    "Substantial original engineering: algorithms, architecture or integrations.",
    "Sophisticated engineering that would impress a senior engineer.",
]

DEFAULT_AI_CRITERIA: list[dict[str, Any]] = [
    {
        "key": "features",
        "title": "Problem statement coverage",
        "description": "Required features of the chosen problem statement, each verified against the code with cited evidence.",
        "weight": 30,
        "method": "features",
        "anchors": [],
    },
    {
        "key": "solution_fit",
        "title": "Solution fit and completeness",
        "description": "How completely and convincingly the code solves the chosen problem statement.",
        "weight": 20,
        "method": "llm",
        "anchors": LLM_FIT_ANCHORS,
    },
    {
        "key": "technical_depth",
        "title": "Technical depth",
        "description": "How much original, non-trivial engineering the code contains.",
        "weight": 10,
        "method": "llm",
        "anchors": LLM_DEPTH_ANCHORS,
    },
    {
        "key": "code_quality",
        "title": "Code quality",
        "description": "Complexity, function size, duplication, documentation and file organization (language-neutral metrics).",
        "weight": 15,
        "method": "quality",
        "anchors": [],
    },
    {
        "key": "security",
        "title": "Security hygiene",
        "description": "Leaked secrets, injection-prone code and insecure configuration, mapped to the OWASP Top 10; secure practices earn credit.",
        "weight": 15,
        "method": "security",
        "anchors": [],
    },
    {
        "key": "practices",
        "title": "Engineering practices",
        "description": "README and setup instructions, tests, dependency manifests, environment hygiene and deployability.",
        "weight": 10,
        "method": "practices",
        "anchors": [],
    },
]

DEFAULT_JUDGE_CRITERIA: list[dict[str, Any]] = [
    {
        "key": "innovation",
        "title": "Innovation and originality",
        "description": "Is the idea or approach new, surprising or clever?",
        "weight": 25,
        "method": "judge",
        "anchors": [],
    },
    {
        "key": "execution",
        "title": "Technical execution",
        "description": "Does the demo show a working, technically sound implementation?",
        "weight": 25,
        "method": "judge",
        "anchors": [],
    },
    {
        "key": "impact",
        "title": "Impact and usefulness",
        "description": "Would real users benefit? Is the problem worth solving?",
        "weight": 20,
        "method": "judge",
        "anchors": [],
    },
    {
        "key": "presentation",
        "title": "Presentation and demo",
        "description": "Clarity of the pitch, quality of the demo, handling of questions.",
        "weight": 15,
        "method": "judge",
        "anchors": [],
    },
    {
        "key": "feasibility",
        "title": "Feasibility and scalability",
        "description": "Could this be deployed and grown beyond the hackathon?",
        "weight": 15,
        "method": "judge",
        "anchors": [],
    },
]
