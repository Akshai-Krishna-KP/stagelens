"""Live public Ollama catalog discovery and model-manifest metadata."""

import json
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from . import __version__
from .model_names import is_cloud_tag, repository
from .model_names import split_model as parse_model


class CatalogError(RuntimeError):
    pass


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    description: str = ""


@dataclass(frozen=True)
class SearchPage:
    entries: list[CatalogEntry]
    has_more: bool = False


def split_model(value: str) -> tuple[str, str]:
    try:
        return parse_model(value)
    except ValueError as exc:
        raise CatalogError(str(exc)) from exc


class CatalogParser(HTMLParser):
    """Extract model cards and tag links without depending on CSS class names."""

    def __init__(self, family: str | None = None):
        super().__init__(convert_charrefs=True)
        self.family = family
        self.entries: dict[str, CatalogEntry] = {}
        self.active: str | None = None
        self.heading = False
        self.paragraph = False
        self.description: list[str] = []
        self.next_page = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        target = urlsplit(attributes.get("hx-get", ""))
        if target.path == "/search" and "page" in parse_qs(target.query):
            self.next_page = True
        if tag == "a":
            self.active = None
            self.heading = False
            self.description = []
            link = urlsplit(attributes.get("href", ""))
            if link.netloc or link.scheme or link.query or link.fragment:
                return
            name = unquote(link.path.removeprefix("/library/") if link.path.startswith("/library/")
                           else link.path.removeprefix("/"))
            try:
                family, model_tag = split_model(name)
            except CatalogError:
                return
            if self.family is not None:
                if family != self.family or ":" not in name:
                    return
                if is_cloud_tag(model_tag):
                    return
            elif ":" in name:
                return
            self.active = name
        elif self.active and tag == "h2":
            self.heading = True
        elif self.active and tag == "p":
            self.paragraph = True

    def handle_data(self, data):
        if self.active and self.paragraph:
            self.description.append(data)

    def handle_endtag(self, tag):
        if tag == "p":
            self.paragraph = False
        if tag == "a" and self.active:
            if self.family is not None or self.heading:
                description = " ".join(" ".join(self.description).split())
                self.entries.setdefault(self.active, CatalogEntry(self.active, description[:500]))
            self.active = None


class CatalogClient:
    def __init__(self, timeout: float = 15):
        self.timeout = timeout

    def _get(self, url: str, **kwargs) -> bytes:
        try:
            with httpx.stream("GET", url, timeout=self.timeout,
                              headers={"User-Agent": f"stagelens/{__version__}"},
                              follow_redirects=True, **kwargs) as response:
                response.raise_for_status()
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 4_000_000:
                        raise CatalogError("Catalog response is too large; narrow your search.")
                return bytes(chunks)
        except httpx.HTTPError as exc:
            raise CatalogError("Cannot reach Ollama's public catalog. Check your connection and retry.") from exc

    def search(self, query: str = "", page: int = 1) -> SearchPage:
        params = {"q": query.strip(), "c": "local"}
        if page > 1:
            params["page"] = str(page)
        document = self._get("https://ollama.com/search", params=params)
        parser = CatalogParser()
        parser.feed(document.decode("utf-8", errors="replace"))
        if not parser.entries and b"/library/" in document:
            raise CatalogError("Ollama's catalog page could not be parsed; its format may have changed.")
        return SearchPage(list(parser.entries.values()), parser.next_page)

    def tags(self, family: str) -> list[CatalogEntry]:
        name, _ = split_model(family)
        if ":" in family:
            raise CatalogError("Choose a model family before browsing its tags.")
        document = self._get(f"https://ollama.com/{repository(name)}/tags")
        parser = CatalogParser(family=name)
        parser.feed(document.decode("utf-8", errors="replace"))
        if not parser.entries:
            raise CatalogError("No local model tags found. Try another model or retry if the site changed.")
        return list(parser.entries.values())

    def model_size(self, model: str) -> int:
        """Read manifest sizes; no model weights are downloaded."""
        name, tag = split_model(model)
        if is_cloud_tag(tag):
            raise CatalogError("Choose a local model tag.")
        document = self._get(f"https://registry.ollama.ai/v2/{repository(name)}/manifests/{tag}")
        try:
            layers = json.loads(document)["layers"]
            if not isinstance(layers, list) or not layers:
                raise ValueError
            total = 0
            for layer in layers:
                size = layer["size"]
                if type(size) is not int or size < 0:
                    raise ValueError
                total += size
            if not total:
                raise ValueError
            return total
        except (ValueError, KeyError, TypeError) as exc:
            raise CatalogError("Ollama returned an invalid model manifest; size is unknown.") from exc
