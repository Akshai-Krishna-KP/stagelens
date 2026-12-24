"""Keyboard-driven discovery of model families and exact tags."""

import asyncio

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.theme import Theme
from textual.widgets import Button, DataTable, Footer, Header, Input, Static

from .catalog import CatalogClient, CatalogEntry, CatalogError


class ModelBrowser(App[str | None]):
    TITLE = "StageLens · Ollama models"
    CSS = """
    Screen {
        padding: 0 2;
        background: ansi_default;
        color: $foreground;
    }
    Header, Footer { background: ansi_default; color: $primary; }
    #intro { height: auto; margin: 1 0; }
    #query {
        margin-bottom: 1;
        background: ansi_default;
        border: tall $border-blurred;
    }
    #query:focus { border: tall $primary; background-tint: transparent; }
    #query > .input--cursor { background: $primary; color: #000000; }
    #results {
        height: 1fr;
        background: ansi_default;
        background-tint: transparent;
        scrollbar-background: ansi_default;
        scrollbar-background-hover: ansi_default;
        scrollbar-background-active: ansi_default;
        scrollbar-corner-color: ansi_default;
        scrollbar-color: $secondary;
        scrollbar-color-hover: $primary;
        scrollbar-color-active: $primary;
    }
    #results:focus { background-tint: transparent; }
    #results > .datatable--header {
        background: ansi_default;
        background-tint: transparent;
        color: $primary;
        text-style: bold;
    }
    #results > .datatable--cursor { background: $secondary; color: $foreground; }
    #results:focus > .datatable--cursor { background: $primary; color: #000000; }
    #results > .datatable--hover { background: $secondary; color: $foreground; }
    #status { height: auto; min-height: 2; margin: 1 0; color: $primary; }
    #buttons { height: auto; margin-bottom: 1; }
    Button {
        margin-right: 1;
        background: ansi_default;
        color: $primary;
        border: tall $secondary;
    }
    Button:focus { border: tall $primary; background-tint: transparent; }
    Button:hover { background: $primary; color: #000000; border: tall $primary; }
    Button:disabled { color: $secondary; }
    #use { background: $primary; color: #000000; border: tall $primary; }
    #use:disabled { background: ansi_default; color: $secondary; }

    """
    BINDINGS = [("ctrl+q", "cancel", "Quit"), ("escape", "back", "Back"),
                ("ctrl+s", "select", "Use tag")]

    def __init__(self, query: str = "", *, catalog: CatalogClient | None = None):
        # Keep ANSI's default background intact so the terminal controls opacity.
        super().__init__(ansi_color=True)
        self.register_theme(Theme(
            name="stagelens-red", primary="#ef4444", secondary="#991b1b",
            accent="#ef4444", foreground="#f5f5f5", background="#000000",
            surface="#000000", panel="#000000", dark=True,
            variables={
                "border": "#ef4444", "border-blurred": "#991b1b",
                "block-cursor-background": "#ef4444",
                "block-cursor-foreground": "#000000",
                "block-hover-background": "#991b1b",
                "input-selection-background": "#991b1b",
                "input-selection-foreground": "#f5f5f5",
                "footer-background": "ansi_default",
                "footer-item-background": "ansi_default",
                "footer-key-background": "ansi_default",
                "footer-key-foreground": "#ef4444",
                "footer-description-background": "ansi_default",
                "footer-description-foreground": "#f5f5f5",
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
        self.load_search()

    def status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def busy(self) -> None:
        self.query_one(DataTable).loading = True
        for key in ("use", "more"):
            self.query_one(f"#{key}", Button).disabled = True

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
    async def load_search(self, more: bool = False) -> None:
        self.family = None
        self.busy()
        self.status("Searching Ollama…")
        query = self.search_query if more else self.query_one(Input).value
        next_page = self.page + 1 if more else 1
        try:
            result = await asyncio.to_thread(self.catalog.search, query, next_page)
        except CatalogError as exc:
            self.entries = []
            self.has_more = False
            self.status(str(exc))
        else:
            self.page = next_page
            self.search_query = query
            combined = self.entries + result.entries if more else result.entries
            self.entries = list({entry.name: entry for entry in combined}.values())
            self.has_more = result.has_more
            self.status(f"{len(self.entries)} models. Select a row with Enter to browse tags."
                        if self.entries else "No matching models. Try a different query.")
        self.show_entries()

    @work(exclusive=True, group="catalog")
    async def load_tags(self, name: str) -> None:
        self.family = name
        self.busy()
        self.query_one("#back", Button).disabled = False
        self.status(f"Loading tags for {name}…")
        try:
            self.entries = await asyncio.to_thread(self.catalog.tags, name)
        except CatalogError as exc:
            self.entries = []
            self.status(str(exc))
        else:
            self.status(f"{name}: choose an exact tag, then press Enter or Ctrl+S to save it.")
        self.show_entries()
        self.query_one(DataTable).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.load_search()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self.query_one(DataTable).loading:
            return
        name = str(event.row_key.value)
        if self.family is None:
            self.load_tags(name)
        else:
            self.action_select()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "back":
            self.action_back()
        elif event.button.id == "more":
            self.load_search(more=True)
        elif event.button.id == "use":
            self.action_select()

    def action_back(self) -> None:
        if self.family is not None:
            self.load_search()
            self.query_one(Input).focus()

    def action_select(self) -> None:
        table = self.query_one(DataTable)
        if self.family is not None and self.entries and not table.loading:
            self.exit(self.entries[table.cursor_row].name)

    def action_cancel(self) -> None:
        self.exit(None)


def browse_models(query: str = "") -> str | None:
    return ModelBrowser(query).run()
