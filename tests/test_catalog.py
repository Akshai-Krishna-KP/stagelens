import unittest
from unittest.mock import patch

import httpx

from stagelens.catalog import CatalogClient, CatalogError, CatalogParser

SEARCH = b'''<html><a href="/search">Models</a>
<a href="/library/test-coder"><h2>test-coder</h2><p>A &amp; B coding model.</p></a>
<a href="/someone/community"><h2>community</h2><p>Community model.</p></a>
<a href="https://example.invalid/library/unsafe"><h2>External</h2></a>
<a href="/use-cases/coding">Navigation</a>
<div hx-get="/search?page=2&amp;q=test"></div></html>'''
TAGS = b'''<a href="/library/test-coder:latest">Latest</a>
<a href="/library/test-coder:3b-q4"><span>Small</span></a>
<a href="/library/test-coder:3b-q4">Duplicate desktop link</a>
<a href="/library/test-coder:cloud">Cloud</a>
<a href="/library/test-coder:3b-cloud">Cloud variant</a>
<a href="/library/other:latest">Other family</a>'''


class CatalogTests(unittest.TestCase):
    def test_search_extracts_live_cards_and_pagination(self):
        with patch.object(CatalogClient, "_get", return_value=SEARCH):
            result = CatalogClient().search("test")
        self.assertEqual([entry.name for entry in result.entries], ["test-coder", "someone/community"])
        self.assertEqual(result.entries[0].description, "A & B coding model.")
        self.assertTrue(result.has_more)

    def test_tags_are_deduplicated_and_cloud_tags_excluded(self):
        with patch.object(CatalogClient, "_get", return_value=TAGS):
            tags = CatalogClient().tags("test-coder")
        self.assertEqual([entry.name for entry in tags], ["test-coder:latest", "test-coder:3b-q4"])

    def test_no_results_is_valid(self):
        with patch.object(CatalogClient, "_get", return_value=b"<p>No models found</p>"):
            self.assertEqual(CatalogClient().search("unknown").entries, [])

    def test_changed_markup_is_reported(self):
        with patch.object(CatalogClient, "_get", return_value=b'<a href="/library/model">Unknown layout</a>'):
            with self.assertRaises(CatalogError):
                CatalogClient().search()

    def test_model_size_comes_from_manifest(self):
        manifest = b'{"layers":[{"size":1000},{"size":250}]}'
        with patch.object(CatalogClient, "_get", return_value=manifest) as get:
            self.assertEqual(CatalogClient().model_size("someone/model:tag"), 1250)
        self.assertEqual(get.call_args.args[0], "https://registry.ollama.ai/v2/someone/model/manifests/tag")

    def test_invalid_manifest_or_unsafe_name_is_rejected(self):
        for document in (b"not json", b'{"layers":[]}', b'{"layers":[{"size":-1}]}',
                         b'{"layers":[{"size":true}]}'):
            with self.subTest(document=document), patch.object(CatalogClient, "_get", return_value=document):
                with self.assertRaises(CatalogError):
                    CatalogClient().model_size("model:tag")
        for model in ("../bad:tag", "model:tag?query", "https://bad", "model:cloud"):
            with self.subTest(model=model), self.assertRaises(CatalogError):
                CatalogClient().model_size(model)

    def test_network_error_is_actionable(self):
        with patch("stagelens.catalog.httpx.stream", side_effect=httpx.ConnectError("offline")):
            with self.assertRaisesRegex(CatalogError, "connection"):
                CatalogClient().search()

    def test_stream_is_bounded(self):
        response = httpx.Response(200, content=b"x" * 4_000_001,
                                  request=httpx.Request("GET", "https://ollama.com/search"))
        with patch("stagelens.catalog.httpx.stream") as stream:
            stream.return_value.__enter__.return_value = response
            with self.assertRaisesRegex(CatalogError, "too large"):
                CatalogClient().search()
