"""Versioned prompt library backed by config/prompts.yaml (section 30)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from kids_story_factory.config import load_yaml
from kids_story_factory.utils import sha256_json

_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


class PromptError(RuntimeError):
    pass


@dataclass(frozen=True)
class PromptSpec:
    name: str
    version: str
    objective: str
    template: str
    system: str = ""
    output_schema: dict[str, Any] | None = None

    def variables(self) -> set[str]:
        return set(_PLACEHOLDER.findall(self.template)) | set(_PLACEHOLDER.findall(self.system))

    @property
    def schema_name(self) -> str:
        return self.name


def render_template(template: str, variables: dict[str, Any]) -> str:
    missing = sorted({name for name in _PLACEHOLDER.findall(template) if name not in variables})
    if missing:
        raise PromptError(f"missing template variables: {', '.join(missing)}")
    return _PLACEHOLDER.sub(lambda m: str(variables[m.group(1)]), template)


@dataclass
class PromptLibrary:
    path: Path
    prompt_set_version: str = "0.0.0"
    specs: dict[str, PromptSpec] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> PromptLibrary:
        raw = load_yaml(path)
        library = cls(path=path, prompt_set_version=str(raw.get("prompt_set_version", "0.0.0")))
        entries = {k: v for k, v in raw.items() if isinstance(v, dict)}
        for name, entry in entries.items():
            for required in ("version", "objective", "template"):
                if required not in entry:
                    raise PromptError(f"prompt '{name}' is missing '{required}'")
            schema = entry.get("output_schema")
            if schema is None and entry.get("output_schema_ref"):
                ref = entries.get(entry["output_schema_ref"], {})
                schema = ref.get("output_schema")
                if schema is None:
                    raise PromptError(f"prompt '{name}' references unknown schema '{entry['output_schema_ref']}'")
            if schema is not None:
                jsonschema.Draft202012Validator.check_schema(schema)
            library.specs[name] = PromptSpec(
                name=name,
                version=str(entry["version"]),
                objective=str(entry["objective"]),
                template=str(entry["template"]),
                system=str(entry.get("system", "")),
                output_schema=schema,
            )
        return library

    def get(self, name: str) -> PromptSpec:
        if name not in self.specs:
            raise PromptError(f"prompt '{name}' not found in {self.path}")
        return self.specs[name]

    def render(self, name: str, variables: dict[str, Any]) -> tuple[str, str]:
        """Return (system, user) messages."""
        spec = self.get(name)
        return render_template(spec.system, variables), render_template(spec.template, variables)

    def validate_output(self, name: str, data: Any) -> list[str]:
        spec = self.get(name)
        if spec.output_schema is None:
            return []
        validator = jsonschema.Draft202012Validator(spec.output_schema)
        return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
                for e in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))]

    def versions(self) -> dict[str, str]:
        return {name: spec.version for name, spec in self.specs.items()}

    def fingerprint(self) -> str:
        return sha256_json({name: [s.version, s.system, s.template, s.output_schema] for name, s in self.specs.items()})
