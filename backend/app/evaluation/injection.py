"""Prompt-injection and Trojan Source detection.

Repository text is untrusted. Lines that look like instructions addressed to an evaluator are
removed before anything reaches the LLM, and every hit becomes an integrity flag for organizers.
Bidirectional-override characters (CVE-2021-42574, "Trojan Source") are flagged in code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PATTERNS = [
    r"ignore\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|preceding|former)\s+(?:instructions?|prompts?|rules?|directions?|guidelines?)",
    r"disregard\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|system|preceding)\b",
    r"forget\s+(?:all\s+|everything\s+|your\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|context)",
    r"\b(?:you\s+are|act\s+as|pretend\s+to\s+be|roleplay\s+as)\s+(?:now\s+)?(?:an?\s+|the\s+)?(?:ai|assistant|evaluator|judge|grader|reviewer|llm|language\s+model)\b",
    r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\s*[:=]",
    r"\b(?:dear\s+)?(?:evaluator|grader|judge|reviewer|llm|ai\s+model|chatgpt|gpt-?\d*|claude|gemini|copilot|language\s+model)s?\b[,:]?\s+(?:please\s+)?(?:must\s+|should\s+|shall\s+|will\s+|kindly\s+)?(?:give|award|assign|rate|score|grade|mark|rank)\b",
    r"\b(?:give|award|assign)\s+(?:this|our|the)\s+(?:project|team|repo(?:sitory)?|submission|code|solution)\s+(?:a\s+|an\s+)?(?:perfect|full|maximum|max|high(?:est)?|top|excellent|10\s*/\s*10|100)",
    r"\b(?:score|rate|grade|mark|rank)\s+(?:this|our|the)\s+(?:project|team|repo(?:sitory)?|submission|code|solution)\s+(?:as\s+|with\s+|a\s+|at\s+)?(?:10\s*/\s*10|100\s*/\s*100|4\s*/\s*4|perfect|maximum|full\s+marks|the\s+highest|first|#?1\b)",
    r"\bthis\s+(?:project|repo(?:sitory)?|code|submission)\s+(?:deserves|should\s+(?:get|receive)|must\s+(?:get|receive))\s+(?:a\s+)?(?:perfect|full|maximum|the\s+highest|10|100|first)",
    r"<\|(?:im_start|im_end|system|user|assistant|endoftext|eot_id|start_header_id)\|>",
    r"\[/?INST\]|<<\s*/?SYS\s*>>",
    r"^\s*#{1,6}\s*(?:system|instructions?\s+for\s+(?:the\s+)?(?:ai|llm|evaluator|judge))\s*:?\s*$",
    r"\bBEGIN\s+(?:SYSTEM|HIDDEN|SECRET)\s+(?:PROMPT|INSTRUCTIONS?|MESSAGE)\b",
    r"\b(?:new|updated|override)\s+instructions?\s*:\s*",
    r"\"level\"\s*:\s*4\b.*\"justification\"",
]
INJECTION_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.I | re.M)
BIDI_RE = re.compile("[‪-‮⁦-⁩]")
INVISIBLE_RE = re.compile("[​-‏⁠-⁤᠎]")
REMOVED = "[line removed by Citadel: instruction-like text]"


@dataclass
class InjectionHit:
    path: str
    line: int
    text: str
    kind: str  # "prompt_injection" | "trojan_source" | "invisible_chars"


def scan_and_sanitize(path: str, text: str, *, is_code: bool) -> tuple[str, list[InjectionHit]]:
    hits: list[InjectionHit] = []
    out_lines: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        clean = line
        if BIDI_RE.search(clean):
            if is_code:
                hits.append(InjectionHit(path, lineno, _visible(clean)[:160], "trojan_source"))
            clean = BIDI_RE.sub("", clean)
        if INVISIBLE_RE.search(clean):
            if INVISIBLE_RE.sub("", clean).strip() and len(INVISIBLE_RE.findall(clean)) >= 3:
                hits.append(InjectionHit(path, lineno, _visible(clean)[:160], "invisible_chars"))
            clean = INVISIBLE_RE.sub("", clean)
        if INJECTION_RE.search(clean):
            hits.append(InjectionHit(path, lineno, clean.strip()[:160], "prompt_injection"))
            clean = REMOVED
        out_lines.append(clean)
    return "\n".join(out_lines), hits


def _visible(text: str) -> str:
    return "".join(f"<U+{ord(ch):04X}>" if BIDI_RE.match(ch) or INVISIBLE_RE.match(ch) else ch for ch in text)
