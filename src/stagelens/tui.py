"""Keyboard-driven discovery of model families and exact tags."""

import asyncio

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.theme import Theme
from textual.widgets import Button, DataTable, Footer, Header, Input, Static

from .catalog import CatalogClient, CatalogEntry, CatalogError


RED = "#ef4444"
DARK_RED = "#991b1b"
BLACK = "#000000"
TEXT = "#f5f5f5"


class ModelBrowser(App[str | None]):
    TITLE = "StageLens · Ollama models"
    CSS_PATH = "tui.tcss"
    BINDINGS = [("ctrl+q", "cancel", "Quit"), ("escape", "back", "Back"),
                ("ctrl+s", "select", "Use tag")]

    def __init__(self, query: str = "", *, catalog: CatalogClient | None = None):
        # Keep ANSI's default background intact so the terminal controls opacity.
        super().__init__(ansi_color=True)
        self.register_theme(Theme(
            name="stagelens-red", primary=RED, secondary=DARK_RED,
            accent=RED, foreground=TEXT, background=BLACK,
            surface=BLACK, panel=BLACK, dark=True,
            variables={
                "border": RED, "border-blurred": DARK_RED,
                "block-cursor-background": RED,
                "block-cursor-foreground": BLACK,
                "block-hover-background": DARK_RED,
                "input-selection-background": DARK_RED,
                "input-selection-foreground": TEXT,
                "footer-background": "ansi_default",
                "footer-item-background": "ansi_default",
                "footer-key-background": "ansi_default",
                "footer-key-foreground": RED,
                "footer-description-background": "ansi_default",
                "footer-description-foreground": TEXT,
            },
        ))
        self.theme = "stagelens-red"
        self.catalog = catalog or CatalogClient()
        self.initial_query = query
        self.entries: list[CatalogEntry] = []
        self.family: str | None = None
        self.page = 1
        self.has_more = False
        self.search_query = query

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Search Ollama's live local-model catalog. Enter a query, then press Enter.\n"
                     "Choose a model family, then a tag. Selection saves your model; downloads are separate.",
                     id="intro")
        yield Input(value=self.initial_query, placeholder="Search models…", id="query")
        yield DataTable(id="results", cursor_type="row", zebra_stripes=False)
        yield Static("", id="status", markup=False)
        with Horizontal(id="buttons"):
            yield Button("Back", id="back", disabled=True)
            yield Button("More results", id="more", disabled=True)
            yield Button("Use selected tag", id="use", variant="primary", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Model / tag", "Description")
        self.load_catalog()

    def status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def show_entries(self) -> None:
        table = self.query_one(DataTable)
        table.clear()
        for entry in self.entries:
            table.add_row(Text(entry.name), Text(entry.description), key=entry.name)
        table.loading = False
        self.query_one("#back", Button).disabled = self.family is None
        self.query_one("#more", Button).disabled = self.family is not None or not self.has_more
        self.query_one("#use", Button).disabled = self.family is None or not self.entries

    @work(exclusive=True, group="catalog")
    async def load_catalog(self, family: str | None = None, more: bool = False) -> None:
        self.family = family
        table = self.query_one(DataTable)
        table.loading = True
        for key in ("use", "more"):
            self.query_one(f"#{key}", Button).disabled = True
        self.query_one("#back", Button).disabled = family is None
        self.status(f"Loading tags for {family}…" if family else "Searching Ollama…")
        query = self.search_query if more else self.query_one(Input).value
        next_page = self.page + 1 if more else 1
        try:
            if family:
                self.entries = await asyncio.to_thread(self.catalog.tags, family)
            else:
                result = await asyncio.to_thread(self.catalog.search, query, next_page)
                self.page, self.search_query, self.has_more = next_page, query, result.has_more
                combined = self.entries + result.entries if more else result.entries
                self.entries = list({entry.name: entry for entry in combined}.values())
        except CatalogError as exc:
            self.entries = []
            self.has_more = False
            self.status(str(exc))
        else:
            if family:
                self.status(f"{family}: choose an exact tag, then press Enter or Ctrl+S to save it.")
            else:
                self.status(f"{len(self.entries)} models. Select a row with Enter to browse tags."
                            if self.entries else "No matching models. Try a different query.")
        self.show_entries()
        if family:
            table.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.load_catalog()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self.query_one(DataTable).loading:
            return
        name = str(event.row_key.value)
        if self.family is None:
            self.load_catalog(family=name)
        else:
            self.action_select()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.action_back()
        elif event.button.id == "more":
            self.load_catalog(more=True)
        elif event.button.id == "use":
            self.action_select()

    def action_back(self) -> None:
        if self.family is not None:
            self.load_catalog()
            self.query_one(Input).focus()

    def action_select(self) -> None:
        table = self.query_one(DataTable)
        if self.family is not None and self.entries and not table.loading:
            self.exit(self.entries[table.cursor_row].name)

    def action_cancel(self) -> None:
        self.exit(None)


def browse_models(query: str = "") -> str | None:
    return ModelBrowser(query).run()
