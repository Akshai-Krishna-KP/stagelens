"""Canonical model naming rules for catalog discovery and local inference."""

import re

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?")
TAG_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def split_model(value: str) -> tuple[str, str]:
    name, separator, tag = value.partition(":")
    tag = tag if separator else "latest"
    if not MODEL_NAME.fullmatch(name) or not TAG_NAME.fullmatch(tag):
        raise ValueError("Invalid Ollama model name or tag.")
    return name, tag


def normalize_name(value: str) -> str:
    return ":".join(split_model(value))


def is_cloud_tag(tag: str) -> bool:
    return tag == "cloud" or tag.endswith("-cloud")


def repository(name: str) -> str:
    return name if "/" in name else f"library/{name}"
