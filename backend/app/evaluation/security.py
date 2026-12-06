"""Deterministic security review mapped to the OWASP Top 10:2021.

Rules are conservative regular expressions tuned for low false-positive rates on hackathon-sized
code bases. Every finding carries file, line and a (redacted) snippet so organizers can verify or
dismiss it. Penalties are capped per severity, counted once per rule per file, and secure practices
earn a bounded bonus.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.evaluation.scoring_util import clamp, shrink
from app.evaluation.snapshot import Snapshot

PY = frozenset({"Python"})
JS = frozenset({"JavaScript", "TypeScript", "Vue", "Svelte", "Astro"})
JAVA = frozenset({"Java", "Kotlin", "Scala", "Groovy"})
PHP = frozenset({"PHP"})
GO = frozenset({"Go"})
RB = frozenset({"Ruby"})
CS = frozenset({"C#"})
CC = frozenset({"C", "C++"})
SHELL = frozenset({"Shell", "Dockerfile", "PowerShell"})
WEB = frozenset({"HTML"})

SEVERITY_ORDER = ["low", "medium", "high", "critical"]
PENALTY = {"critical": (25.0, 3), "high": (12.0, 4), "medium": (5.0, 6), "low": (1.5, 10)}

OWASP = {
    "A01": "A01:2021 Broken Access Control",
    "A02": "A02:2021 Cryptographic Failures",
    "A03": "A03:2021 Injection",
    "A05": "A05:2021 Security Misconfiguration",
    "A07": "A07:2021 Identification and Authentication Failures",
    "A08": "A08:2021 Software and Data Integrity Failures",
    "A09": "A09:2021 Security Logging and Monitoring Failures",
    "A10": "A10:2021 Server-Side Request Forgery",
}

_PLACEHOLDER = re.compile(
    r"^(?:<[^>]*>|\$\{[^}]*\}|\{\{[^}]*\}\}|%\(?\w*\)?s|x{3,}|\*{3,}|\.{3,}|your[_\- ]?.*|.*example.*|.*dummy.*|"
    r".*placeholder.*|change[_\-]?me.*|test.*|sample.*|fake.*|todo.*|none|null|undefined|password|secret|"
    r"enter.*|insert.*|replace.*|my[_\-]?.*key.*|sk[_\-]test.*|demo.*)$",
    re.I,
)


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    severity: str
    owasp: str
    pattern: re.Pattern[str]
    languages: frozenset[str] | None = None
    secret: bool = False
    value_group: int | None = None  # group holding a secret value to check against placeholders
    advice: str = ""


def _r(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(pattern, flags)


RULES: list[Rule] = [
    # --- secrets (any file) ----------------------------------------------------------------
    Rule("secret.aws_key", "AWS access key committed", "critical", "A02", _r(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), secret=True,
         advice="Revoke the key and load credentials from the environment."),
    Rule("secret.github_token", "GitHub token committed", "critical", "A02",
         _r(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b"), secret=True),
    Rule("secret.openai_key", "OpenAI API key committed", "critical", "A02", _r(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}\b"), secret=True),
    Rule("secret.anthropic_key", "Anthropic API key committed", "critical", "A02", _r(r"\bsk-ant-[A-Za-z0-9_\-]{32,}\b"), secret=True),
    Rule("secret.groq_key", "Groq API key committed", "critical", "A02", _r(r"\bgsk_[A-Za-z0-9]{40,}\b"), secret=True),
    Rule("secret.hf_token", "Hugging Face token committed", "high", "A02", _r(r"\bhf_[A-Za-z0-9]{30,}\b"), secret=True),
    Rule("secret.stripe_live", "Stripe live secret key committed", "critical", "A02", _r(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b"), secret=True),
    Rule("secret.razorpay_live", "Razorpay live key committed", "critical", "A02", _r(r"\brzp_live_[A-Za-z0-9]{14,}\b"), secret=True),
    Rule("secret.slack_token", "Slack token committed", "critical", "A02", _r(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), secret=True),
    Rule("secret.sendgrid", "SendGrid key committed", "critical", "A02", _r(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b"), secret=True),
    Rule("secret.private_key", "Private key committed", "critical", "A02",
         _r(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----"), secret=True),
    Rule("secret.google_api_key", "Google API key in source", "medium", "A02", _r(r"\bAIza[0-9A-Za-z_\-]{35}\b"), secret=True,
         advice="Browser keys are public by design: restrict them by referrer and API in the Google console."),
    Rule("secret.discord_webhook", "Discord webhook URL committed", "high", "A02",
         _r(r"https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{20,}"), secret=True),
    Rule("secret.telegram_bot", "Telegram bot token committed", "high", "A02", _r(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"), secret=True),
    Rule("secret.db_url", "Database URL with password committed", "high", "A02",
         _r(r"\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mariadb|redis|amqp)://[^\s:@/'\"]+:([^\s@/'\"]{3,})@"),
         secret=True, value_group=1),
    Rule("secret.assignment", "Hard-coded credential", "high", "A07",
         _r(r"(?i)\b(?:password|passwd|pwd|secret|secret_key|api_key|apikey|api_secret|access_token|auth_token|client_secret|jwt_secret|private_key)\b[\"']?\s*[:=]\s*[\"']([^\"'\s]{8,})[\"']"),
         secret=True, value_group=1, advice="Move the value to an environment variable."),
    Rule("secret.jwt_literal", "JWT literal in source", "medium", "A02",
         _r(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), secret=True),
    # --- injection (A03) --------------------------------------------------------------------
    Rule("inj.py_sql_format", "SQL built with string formatting", "high", "A03",
         _r(r"\.(?:execute|executemany|executescript|raw)\(\s*(?:f[\"']|[\"'][^\"']*[\"']\s*(?:%|\+|\.format\())"), PY,
         advice="Use parameterized queries (cursor.execute(sql, params)) or the ORM."),
    Rule("inj.js_sql_template", "SQL built with template or concatenation", "high", "A03",
         _r(r"\.(?:query|execute|raw|exec)\(\s*(?:`[^`]*\$\{|[\"'][^\"']*\b(?:SELECT|INSERT|UPDATE|DELETE)\b[^\"']*[\"']\s*\+)", re.I), JS,
         advice="Use placeholders (?, $1) or a query builder."),
    Rule("inj.java_sql_concat", "SQL built by string concatenation", "high", "A03",
         _r(r"(?:executeQuery|executeUpdate|execute|prepareStatement|createQuery)\(\s*\"[^\"]*\"\s*\+\s*\w"), JAVA),
    Rule("inj.php_sql", "SQL query built from request input", "critical", "A03",
         _r(r"(?:mysqli_query|mysql_query|->query|pg_query)\([^;]*\$_(?:GET|POST|REQUEST|COOKIE)"), PHP),
    Rule("inj.go_sql_sprintf", "SQL built with fmt.Sprintf", "high", "A03", _r(r"\.(?:Query|QueryRow|Exec|QueryContext|ExecContext)\(\s*(?:ctx,\s*)?fmt\.Sprintf\("), GO),
    Rule("inj.cs_sql_concat", "SQL built by string concatenation", "high", "A03", _r(r"new\s+SqlCommand\(\s*\$?\"[^\"]*\"\s*\+"), CS),
    Rule("inj.rb_sql_interp", "SQL with string interpolation", "high", "A03", _r(r"\.(?:where|find_by_sql|execute|order)\(\s*\"[^\"]*#\{"), RB),
    Rule("inj.py_eval", "eval/exec on dynamic input", "high", "A03", _r(r"(?<![\w.])(?:eval|exec)\(\s*(?![\"'\)])"), PY),
    Rule("inj.js_eval", "eval or new Function", "high", "A03", _r(r"(?<![\w.$])eval\(|\bnew\s+Function\("), JS),
    Rule("inj.php_eval", "eval on a variable", "high", "A03", _r(r"\beval\(\s*\$"), PHP),
    Rule("inj.py_shell", "Shell command with shell=True", "high", "A03", _r(r"subprocess\.\w+\([^)]*shell\s*=\s*True"), PY),
    Rule("inj.py_os_system", "os.system / os.popen", "medium", "A03", _r(r"\bos\.(?:system|popen)\("), PY),
    Rule("inj.js_child_process", "Shell command built from strings", "high", "A03",
         _r(r"\b(?:exec|execSync)\(\s*(?:`[^`]*\$\{|[\"'][^\"']*[\"']\s*\+)"), JS),
    Rule("inj.php_cmd", "Shell command from request input", "critical", "A03",
         _r(r"\b(?:system|exec|shell_exec|passthru|popen|proc_open)\([^;]*\$_(?:GET|POST|REQUEST)"), PHP),
    Rule("inj.php_include", "File include from request input", "critical", "A03", _r(r"\b(?:include|require)(?:_once)?\s*\(?\s*\$_(?:GET|POST|REQUEST)"), PHP),
    Rule("inj.go_shell", "Shell command via sh -c", "medium", "A03", _r(r"exec\.Command\(\s*\"(?:sh|bash|cmd)\"\s*,\s*\"(?:-c|/c)\""), GO),
    Rule("inj.c_unsafe", "Unsafe C string function", "medium", "A03", _r(r"\b(?:gets|strcpy|strcat|sprintf)\s*\("), CC),
    Rule("xss.inner_html", "innerHTML assigned from a non-literal", "medium", "A03", _r(r"\.(?:innerHTML|outerHTML)\s*\+?=\s*[^;'\"\s]"), JS,
         advice="Use textContent, or sanitize with DOMPurify."),
    Rule("xss.react_dangerous", "dangerouslySetInnerHTML", "medium", "A03", _r(r"dangerouslySetInnerHTML"), JS),
    Rule("xss.document_write", "document.write", "low", "A03", _r(r"\bdocument\.write\("), JS),
    Rule("xss.php_echo", "Request input echoed without encoding", "high", "A03", _r(r"\becho\s+\$_(?:GET|POST|REQUEST)"), PHP),
    Rule("xss.template_safe", "Template autoescaping disabled", "medium", "A03", _r(r"\|\s*safe\b|\{%\s*autoescape\s+false|Markup\(\s*f?[\"']|mark_safe\("), PY),
    # --- deserialization / integrity (A08) ------------------------------------------------------
    Rule("deser.pickle", "Unsafe deserialization (pickle/marshal)", "medium", "A08", _r(r"\b(?:pickle|cPickle|marshal|dill)\.loads?\("), PY),
    Rule("deser.yaml", "yaml.load without SafeLoader", "medium", "A08", _r(r"\byaml\.load\((?![^)]*Loader\s*=\s*(?:yaml\.)?(?:Safe|Base|CSafe)Loader)"), PY),
    Rule("deser.java", "Java native deserialization", "medium", "A08", _r(r"\bnew\s+ObjectInputStream\("), JAVA),
    Rule("deser.php", "unserialize on request input", "high", "A08", _r(r"\bunserialize\(\s*\$_"), PHP),
    Rule("deser.dotnet", "BinaryFormatter deserialization", "medium", "A08", _r(r"\bBinaryFormatter\b"), CS),
    Rule("integrity.curl_pipe", "Piping a download into a shell", "medium", "A08", _r(r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:sudo\s+)?(?:ba)?sh\b"), SHELL),
    Rule("integrity.http_script", "Script loaded over plain HTTP", "low", "A08", _r(r"<script[^>]+src=[\"']http://", re.I), WEB | JS),
    # --- cryptography (A02) -----------------------------------------------------------------
    Rule("crypto.weak_password_hash", "Password hashed with MD5/SHA-1", "medium", "A02", _r(r"(?i)(?:md5|sha1)\w*\([^)\n]{0,60}pass"), None,
         advice="Use bcrypt, scrypt or Argon2 for passwords."),
    Rule("crypto.weak_hash_py", "MD5/SHA-1 in use", "low", "A02", _r(r"\bhashlib\.(?:md5|sha1)\("), PY),
    Rule("crypto.weak_hash_js", "MD5/SHA-1 in use", "low", "A02", _r(r"createHash\(\s*[\"'](?:md5|sha1)[\"']\)", re.I), JS),
    Rule("crypto.weak_hash_java", "MD5/SHA-1 in use", "low", "A02", _r(r"MessageDigest\.getInstance\(\s*\"(?:MD5|SHA-?1)\""), JAVA),
    Rule("crypto.weak_cipher", "Weak cipher or ECB mode", "medium", "A02", _r(r"(?:Cipher\.getInstance\(\s*\"(?:DES|RC4|AES/ECB|DESede)|\bAES\.MODE_ECB\b|createCipheriv\(\s*[\"'](?:des|rc4|aes-\d+-ecb))", re.I)),
    Rule("crypto.insecure_random", "Non-cryptographic randomness for secrets", "medium", "A02",
         _r(r"(?i)(?:token|secret|password|otp|nonce|salt|session)\w*\s*=.{0,40}(?:\brandom\.(?:random|randint|choice|choices)\(|Math\.random\()")),
    Rule("auth.jwt_hardcoded_secret", "JWT signed with a hard-coded secret", "high", "A07",
         _r(r"\bjwt\.(?:sign|encode)\(\s*[^,]+,\s*[\"'][^\"']{3,}[\"']")),
    Rule("auth.jwt_no_verify", "JWT signature verification disabled", "high", "A07",
         _r(r"(?i)verify_signature[\"']?\s*:\s*False|jwt\.decode\([^)]*verify\s*=\s*False|algorithms\s*=\s*\[\s*[\"']none[\"']")),
    Rule("auth.plaintext_compare", "Password compared in plain text", "medium", "A07",
         _r(r"(?:\.password|\[[\"']password[\"']\])\s*===?\s*(?:req|request|body|form|data|args)\b")),
    # --- misconfiguration (A05) ---------------------------------------------------------------
    Rule("config.debug_flask", "Debug mode enabled", "medium", "A05", _r(r"\.run\([^)]*debug\s*=\s*True|^\s*DEBUG\s*=\s*True\b", re.M), PY),
    Rule("config.tls_verify_py", "TLS certificate verification disabled", "medium", "A05", _r(r"\bverify\s*=\s*False\b"), PY),
    Rule("config.tls_verify_js", "TLS certificate verification disabled", "medium", "A05", _r(r"rejectUnauthorized\s*:\s*false"), JS),
    Rule("config.tls_env", "TLS verification disabled process-wide", "high", "A05", _r(r"NODE_TLS_REJECT_UNAUTHORIZED[\"']?\]?\s*=\s*[\"']?0")),
    Rule("config.tls_go", "TLS verification disabled", "medium", "A05", _r(r"InsecureSkipVerify\s*:\s*true"), GO),
    Rule("config.cors_wildcard", "CORS allows any origin", "low", "A05",
         _r(r"Access-Control-Allow-Origin[\"']?\s*[:,]\s*[\"']\*[\"']|allow_origins\s*=\s*\[\s*[\"']\*[\"']\s*\]|\bcors\(\s*\)|\bCORS\(\s*app\s*\)|origin\s*:\s*[\"']\*[\"']")),
    # --- access control / SSRF / logging --------------------------------------------------
    Rule("access.path_traversal", "File path taken from request input", "medium", "A01",
         _r(r"(?:\bopen|send_file|send_from_directory|sendFile|readFile|readFileSync|createReadStream)\(\s*(?:request\.(?:args|form|values|json)|req\.(?:query|params|body))")),
    Rule("ssrf.request_url", "Outbound request to a user-supplied URL", "medium", "A10",
         _r(r"(?:requests\.(?:get|post|put)|urllib\.request\.urlopen|axios(?:\.(?:get|post))?|fetch|http\.get)\(\s*(?:request\.(?:args|form|json)|req\.(?:query|body|params))")),
    Rule("log.secret_logged", "Secret written to logs", "low", "A09",
         _r(r"(?i)(?:console\.log|print|logger\.\w+|logging\.\w+|System\.out\.println)\([^)\n]*\b(?:password|secret|api_key|token)\b(?![\"'])")),
]

POSITIVE_PRACTICES: list[tuple[str, str, int, re.Pattern[str]]] = [
    ("password_hashing", "Passwords hashed with bcrypt/scrypt/Argon2/PBKDF2", 4,
     _r(r"\b(?:bcrypt|argon2|scrypt|passlib|pbkdf2|generate_password_hash|password_hash\(|BCryptPasswordEncoder|Argon2PasswordEncoder)", re.I)),
    ("orm_or_params", "ORM or parameterized queries", 3,
     _r(r"\b(?:sqlalchemy|prisma|mongoose|sequelize|typeorm|knex|drizzle-orm|django\.db|ActiveRecord|gorm|PreparedStatement|jdbcTemplate|Hibernate|EntityFramework|DbContext)\b")),
    ("input_validation", "Schema-based input validation", 3,
     _r(r"\b(?:pydantic|marshmallow|zod|joi|yup|express-validator|class-validator|jakarta\.validation|javax\.validation|@Valid\b|cerberus|wtforms|valibot)", re.I)),
    ("security_headers", "Security headers / CSP", 2,
     _r(r"\b(?:helmet|Content-Security-Policy|flask[_-]talisman|SecurityMiddleware|SECURE_HSTS_SECONDS|Strict-Transport-Security)", re.I)),
    ("rate_limiting", "Rate limiting", 2,
     _r(r"\b(?:express-rate-limit|rateLimit\(|slowapi|flask[_-]limiter|django[_-]ratelimit|rate-limiter-flexible|@RateLimiter|throttle)", re.I)),
    ("csrf", "CSRF protection", 2, _r(r"\b(?:csurf|CSRFProtect|csrf_token|CsrfViewMiddleware|csrf\(\)|X-CSRF-Token|SameSite)", re.I)),
    ("env_secrets", "Secrets read from the environment", 2, _r(r"(?:process\.env\.|os\.environ|os\.getenv\(|load_dotenv|System\.getenv\(|dotenv)")),
]


def _redact(value: str) -> str:
    if len(value) <= 8:
        return "****"
    return value[:4] + "…" + value[-2:]


def _downgrade(severity: str) -> str:
    idx = SEVERITY_ORDER.index(severity)
    return SEVERITY_ORDER[max(0, idx - 1)]


def analyze_security(snapshot: Snapshot) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    positives: dict[str, dict[str, Any]] = {}
    for f in snapshot.files:
        if f.is_generated:
            continue
        language = f.language
        is_test = f.is_test
        lines = f.text.splitlines()
        if len(lines) > 20000:
            continue
        for rule in RULES:
            if rule.languages is not None and language not in rule.languages:
                continue
            if not rule.secret and language is None:
                continue
            for lineno, line in enumerate(lines, start=1):
                if len(line) > 2000:
                    continue
                match = rule.pattern.search(line)
                if not match:
                    continue
                if rule.value_group is not None:
                    value = match.group(rule.value_group) or ""
                    if _PLACEHOLDER.match(value) or value.lower().startswith(("process.env", "os.environ", "env(")):
                        continue
                if rule.id == "xss.react_dangerous" and re.search(r"DOMPurify|sanitize", f.text):
                    continue
                severity = rule.severity
                if is_test and not rule.secret:
                    severity = _downgrade(severity)
                snippet = line.strip()[:160]
                if rule.secret:
                    snippet = snippet.replace(match.group(0), _redact(match.group(0)))
                findings.append(
                    {
                        "rule": rule.id,
                        "title": rule.title,
                        "severity": severity,
                        "owasp": OWASP[rule.owasp],
                        "path": f.path,
                        "line": lineno,
                        "snippet": snippet,
                        "advice": rule.advice,
                    }
                )
                if len(findings) >= 400:
                    break
        if f.is_code or f.name.lower() in {"package.json", "requirements.txt", "pyproject.toml", "pom.xml", "build.gradle", "go.mod", "composer.json", "gemfile"}:
            for key, label, points, pattern in POSITIVE_PRACTICES:
                if key not in positives and pattern.search(f.text):
                    positives[key] = {"practice": label, "points": points, "path": f.path}

    for path in snapshot.sensitive_files:
        name = path.rsplit("/", 1)[-1].lower()
        severity = "critical" if name.endswith((".pem", ".key", ".p12", ".pfx", ".ppk")) or name.startswith("id_") else "high"
        findings.append(
            {
                "rule": "secret.sensitive_file",
                "title": "Sensitive file committed",
                "severity": severity,
                "owasp": OWASP["A02"],
                "path": path,
                "line": None,
                "snippet": name,
                "advice": "Delete it from git history, rotate what it contained, and add it to .gitignore.",
            }
        )

    if any(name.startswith(".env") and any(h in name for h in ("example", "sample", "template")) for name in (p.rsplit("/", 1)[-1].lower() for p in snapshot.tree_paths)):
        positives.setdefault("env_template", {"practice": "Environment template (.env.example)", "points": 2, "path": None})

    # Penalties: once per (rule, file), capped per severity.
    unique: dict[tuple[str, str], str] = {}
    for item in findings:
        key = (item["rule"], item["path"])
        current = unique.get(key)
        if current is None or SEVERITY_ORDER.index(item["severity"]) > SEVERITY_ORDER.index(current):
            unique[key] = item["severity"]
    counts = {sev: 0 for sev in SEVERITY_ORDER}
    for severity in unique.values():
        counts[severity] += 1
    penalty = sum(PENALTY[sev][0] * min(counts[sev], PENALTY[sev][1]) for sev in SEVERITY_ORDER)
    bonus = min(15, sum(p["points"] for p in positives.values()))
    raw = clamp(100 - penalty + bonus)

    code_lines = snapshot.code_lines
    if code_lines < 30:
        score = 0.0
        note = "Too little source code to assess."
    else:
        score = clamp(shrink(raw, min(1.0, code_lines / 300)))
        note = None
    findings.sort(key=lambda x: (-SEVERITY_ORDER.index(x["severity"]), x["path"], x["line"] or 0))
    return {
        "score": round(score, 2),
        "raw_score": round(raw, 2),
        "penalty": round(penalty, 2),
        "bonus": bonus,
        "counts": counts,
        "findings": findings[:150],
        "findings_total": len(findings),
        "positives": list(positives.values()),
        "note": note,
    }
