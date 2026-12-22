"""Single-pass egress redactor and 0% leak verification gate."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import dataclasses
import pathlib
import re
from typing import Any

from harness_update_engine import config
from harness_update_engine import exceptions

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:
    tomllib = None  # type: ignore[assignment]


@dataclasses.dataclass(frozen=True)
class RedactionRule:
    """One named single-pass redaction pattern and placeholder."""

    name: str
    pattern: str
    replacement: str


# Default egress rules covering FORBIDDEN_LEAK_PATTERNS + secrets/PII/paths.
FORBIDDEN_LEAK_PATTERNS: tuple[RedactionRule, ...] = (
    RedactionRule(
        name="private_key_block",
        pattern=(
            r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----"
            r"[\s\S]*?-----END [A-Z0-9 ]+PRIVATE KEY-----"
        ),
        replacement="[REDACTED_PRIVATE_KEY]",
    ),
    RedactionRule(
        name="anthropic_api_key",
        pattern=r"\bsk-ant-[A-Za-z0-9_-]{12,}\b",
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        name="openai_api_key",
        pattern=r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b",
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        name="github_token",
        pattern=r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b",
        replacement="[REDACTED_TOKEN]",
    ),
    RedactionRule(
        name="github_pat",
        pattern=r"\bgithub_pat_[A-Za-z0-9_]{20,}\b",
        replacement="[REDACTED_TOKEN]",
    ),
    RedactionRule(
        name="google_api_key",
        pattern=r"\bAIza[0-9A-Za-z_-]{20,}\b",
        replacement="[REDACTED_API_KEY]",
    ),
    RedactionRule(
        name="aws_access_key",
        pattern=r"\bAKIA[0-9A-Z]{16}\b",
        replacement="[REDACTED_AWS_KEY]",
    ),
    RedactionRule(
        name="slack_token",
        pattern=r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b",
        replacement="[REDACTED_TOKEN]",
    ),
    RedactionRule(
        name="bearer_token",
        pattern=r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}\b",
        replacement="Bearer [REDACTED_TOKEN]",
    ),
    RedactionRule(
        name="env_secret_assignment",
        pattern=(
            r"\b(?:OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|"
            r"GITHUB_TOKEN|GH_TOKEN|API_KEY|SECRET_KEY|ACCESS_TOKEN|"
            r"PASSWORD|PASSWD)\s*=\s*['\"]?[^\s'\";,]{6,}['\"]?"
        ),
        replacement="[REDACTED_ENV_SECRET]",
    ),
    RedactionRule(
        name="private_store_path",
        pattern=(
            r"(?:~|/Users/[^/\s]+|/home/[^/\s]+)"
            r"/\.(?:co-writer|research-harness/(?:profile|maintenance))"
            r"(?:/[^\s'\"`)]*)?"
        ),
        replacement="[REDACTED_PRIVATE_STORE]",
    ),
    RedactionRule(
        name="unix_home_path",
        pattern=r"(?:/Users|/home)/[A-Za-z0-9._-]+(?:/[^\s'\"`),;:]*)?",
        replacement="[REDACTED_HOME_PATH]",
    ),
    RedactionRule(
        name="windows_home_path",
        pattern=r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s'\"`),;:]*)?",
        replacement="[REDACTED_HOME_PATH]",
    ),
    RedactionRule(
        name="email_address",
        pattern=r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
        replacement="[REDACTED_EMAIL]",
    ),
)


def _load_toml_rules(rules_path: pathlib.Path) -> list[RedactionRule]:
    """Loads optional extra rules from ``assets/redaction_rules.toml``."""
    if not rules_path.is_file():
        return []
    raw_text = rules_path.read_text(encoding="utf-8")
    parsed: dict[str, Any]
    if tomllib is not None:
        parsed = tomllib.loads(raw_text)
    else:
        try:
            import tomlkit  # noqa: PLC0415

            parsed = dict(tomlkit.parse(raw_text))
        except ImportError:
            return []
    raw_rules = parsed.get("rules") or ()
    out: list[RedactionRule] = []
    for item in raw_rules:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or item.get("id") or "").strip()
        pattern = str(item.get("pattern") or "").strip()
        if pattern.startswith("(?i)") and not pattern.startswith("(?i:"):
            pattern = f"(?i:{pattern[4:]})"
        replacement = str(item.get("replacement") or "[REDACTED]").strip()
        if name and pattern:
            out.append(RedactionRule(name, pattern, replacement))
    return out


class Redactor:
    """Single-pass regex egress redactor with 0% leak verification.

    Compiles all active patterns into one combined regular expression with
    named capture groups so every character is scanned once and placeholders
    are never double-redacted.
    """

    def __init__(
        self,
        rules: Sequence[RedactionRule] | None = None,
        *,
        rules_path: pathlib.Path | None = None,
    ) -> None:
        """Initializes the single-pass redactor.

        Args:
          rules: Optional explicit rule sequence overriding defaults.
          rules_path: Optional TOML path augmenting default rules.
        """
        if rules is not None:
            combined = list(rules)
        else:
            combined = list(FORBIDDEN_LEAK_PATTERNS)
            toml_path = (
                rules_path
                if rules_path is not None
                else config.ASSETS_DIR / "redaction_rules.toml"
            )
            seen = {rule.name for rule in combined}
            for extra in _load_toml_rules(toml_path):
                if extra.name not in seen:
                    combined.append(extra)
                    seen.add(extra.name)
        self._rules: tuple[RedactionRule, ...] = tuple(combined)
        self._group_map: dict[str, RedactionRule] = {}
        parts: list[str] = []
        for idx, rule in enumerate(self._rules):
            group = f"r_{idx}"
            self._group_map[group] = rule
            parts.append(f"(?P<{group}>{rule.pattern})")
        self._compiled = (
            re.compile("|".join(parts)) if parts else re.compile(r"(?!)")
        )

    @property
    def rules(self) -> tuple[RedactionRule, ...]:
        """The immutable tuple of configured redaction rules."""
        return self._rules

    def redact_text(self, text: str) -> tuple[str, int, list[str]]:
        """Redacts ``text`` in a single pass.

        Returns:
          Tuple ``(redacted_text, redaction_count, matched_rule_names)``.
        """
        if not text:
            return text, 0, []
        count = 0
        matched: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            nonlocal count
            group = match.lastgroup
            if group is None:
                return match.group(0)
            rule = self._group_map[group]
            count += 1
            if rule.name not in matched:
                matched.append(rule.name)
            return rule.replacement

        return self._compiled.sub(_replace, text), count, matched

    def redact_value(self, value: Any) -> tuple[Any, int, list[str]]:
        """Recursively redacts all strings inside nested JSON-like values."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, list):
            out_list: list[Any] = []
            total = 0
            names: list[str] = []
            for item in value:
                red, cnt, hit = self.redact_value(item)
                out_list.append(red)
                total += cnt
                for name in hit:
                    if name not in names:
                        names.append(name)
            return out_list, total, names
        if isinstance(value, Mapping):
            out_map: dict[str, Any] = {}
            total = 0
            names = []
            for key, item in value.items():
                red, cnt, hit = self.redact_value(item)
                out_map[str(key)] = red
                total += cnt
                for name in hit:
                    if name not in names:
                        names.append(name)
            return out_map, total, names
        return value, 0, []

    def verify_zero_leaks(self, text: str) -> dict[str, Any]:
        """Verifies that ``text`` contains zero forbidden leak matches."""
        hits: list[dict[str, Any]] = []
        for match in self._compiled.finditer(text):
            group = match.lastgroup
            rule_name = (
                self._group_map[group].name if group is not None else "unknown"
            )
            hits.append(
                {
                    "rule": rule_name,
                    "start": match.start(),
                    "end": match.end(),
                }
            )
        return {
            "ok": not hits,
            "leak_count": len(hits),
            "hits": hits,
        }

    def assert_zero_leaks(self, text: str, *, context: str = "egress") -> None:
        """Raises RedactionLeakError if any forbidden leak pattern remains."""
        report = self.verify_zero_leaks(text)
        if not report["ok"]:
            raise exceptions.RedactionLeakError(
                f"Detected {report['leak_count']} unredacted leak(s) in "
                f"{context}.",
                details=report,
            )


def default_redactor(
    rules_path: pathlib.Path | None = None,
) -> Redactor:
    """Constructs a Redactor using default rules + optional TOML rules."""
    return Redactor(rules_path=rules_path)


def redact_text(text: str) -> tuple[str, int, list[str]]:
    """Convenience single-pass redaction helper."""
    return default_redactor().redact_text(text)


def verify_zero_leaks(text: str) -> dict[str, Any]:
    """Convenience 0% leak verification helper."""
    return default_redactor().verify_zero_leaks(text)
