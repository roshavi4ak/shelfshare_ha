"""Validate the distributable integration, including duplicate YAML/JSON keys."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "shelfshare"


class UniqueKeyLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f"Duplicate YAML key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping
)
UniqueKeyLoader.add_constructor("!input", yaml.SafeLoader.construct_scalar)


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def shape(value):
    if isinstance(value, dict):
        return {key: shape(item) for key, item in value.items()}
    return type(value).__name__


def main():
    for name in (
        "__init__.py",
        "api.py",
        "config_flow.py",
        "coordinator.py",
        "sensor.py",
        "diagnostics.py",
        "manifest.json",
        "services.yaml",
        "strings.json",
    ):
        if not (COMPONENT / name).is_file():
            raise ValueError(f"Missing {name}")
    for path in COMPONENT.glob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for path in [
        ROOT / "hacs.json",
        *COMPONENT.glob("*.json"),
        *(COMPONENT / "translations").glob("*.json"),
    ]:
        json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)
    for path in [
        COMPONENT / "services.yaml",
        *(ROOT / "examples").glob("*.yaml"),
        *(ROOT / ".github" / "workflows").glob("*.yml"),
    ]:
        documents = list(
            yaml.load_all(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
        )
        if not documents or not all(
            isinstance(document, dict) for document in documents
        ):
            raise ValueError(f"Invalid YAML documents: {path}")
    source = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    for locale in ("en", "bg", "de", "es", "fr"):
        translated = json.loads(
            (COMPONENT / "translations" / f"{locale}.json").read_text(encoding="utf-8")
        )
        if shape(translated) != shape(source):
            raise ValueError(f"Translation structure differs: {locale}")
    print("ShelfShare integration syntax, examples and five translations validated.")


if __name__ == "__main__":
    main()
