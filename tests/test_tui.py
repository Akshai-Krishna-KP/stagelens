import unittest

from textual.widgets import DataTable, Input, Static

from stagelens.catalog import CatalogEntry, CatalogError, SearchPage
from stagelens.tui import ModelBrowser


class FakeCatalog:
    def __init__(self):
        self.queries = []
        self.failure = False

    def search(self, query, page=1):
        self.queries.append((query, page))
        if self.failure:
            raise CatalogError("Cannot reach catalog. Retry.")
        return SearchPage([CatalogEntry(f"coder-{page}", "Example model")], page == 1)

    def tags(self, name):
        return [CatalogEntry(name + ":small"), CatalogEntry(name + ":large")]


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    async def settle(self, app, pilot):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

    async def test_keyboard_search_browse_and_select(self):
        catalog = FakeCatalog()
        app = ModelBrowser(catalog=catalog)
        async with app.run_test() as pilot:
            await self.settle(app, pilot)
            await pilot.click("#query")
            await pilot.press("c", "o", "d", "e", "enter")
            await self.settle(app, pilot)
            self.assertEqual(catalog.queries[-1], ("code", 1))
            await pilot.press("tab", "enter")
            await self.settle(app, pilot)
            self.assertEqual(app.family, "coder-1")
            await pilot.press("down", "enter")
        self.assertEqual(app.return_value, "coder-1:large")

    async def test_cancel_returns_no_selection(self):
        app = ModelBrowser(catalog=FakeCatalog())
        async with app.run_test() as pilot:
            await self.settle(app, pilot)
            await pilot.press("ctrl+q")
        self.assertIsNone(app.return_value)

    async def test_more_results_and_back(self):
        app = ModelBrowser(catalog=FakeCatalog())
        async with app.run_test() as pilot:
            await self.settle(app, pilot)
            await pilot.click("#more")
            await self.settle(app, pilot)
            self.assertEqual(app.query_one(DataTable).row_count, 2)
            app.query_one(DataTable).focus()
            await pilot.press("enter")
            await self.settle(app, pilot)
            self.assertIsNotNone(app.family)
            await pilot.press("escape")
            await self.settle(app, pilot)
            self.assertIsNone(app.family)

    async def test_network_failure_and_retry(self):
        catalog = FakeCatalog()
        catalog.failure = True
        app = ModelBrowser(catalog=catalog)
        async with app.run_test(size=(60, 20)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual(app.query_one(DataTable).row_count, 0)
            self.assertIn("Cannot reach", str(app.query_one("#status", Static).content))
            catalog.failure = False
            app.query_one("#query", Input).focus()
            await pilot.press("enter")
            await self.settle(app, pilot)
            self.assertEqual(app.query_one(DataTable).row_count, 1)
