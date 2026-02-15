"""Browser lifecycle and page interaction helpers using Playwright.

This module manages a singleton browser instance so that multiple tool
invocations share the same browser context, avoiding launch overhead on
every call.  The browser is started lazily on the first tool call and
reuses a single BrowserContext (with a fresh Page per navigation).

Environment variables
---------------------
BROWSER          chromium | firefox | webkit  (default: chromium)
HEADLESS         true | false                 (default: true)
DEFAULT_TIMEOUT  milliseconds                 (default: 30000)
"""

from __future__ import annotations

import asyncio
import base64
import os
from dataclasses import dataclass, field
from typing import Optional

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)


@dataclass
class ConsoleMessage:
    """Structured representation of a browser console message."""
    type: str       # "log" | "error" | "warning" | "info" | "debug"
    text: str
    location: str   # e.g. "http://localhost:3000/main.js:42"


@dataclass
class PageSnapshot:
    """All the information captured from a single page visit."""
    url: str
    title: str
    screenshot_png_base64: str
    console_messages: list[ConsoleMessage] = field(default_factory=list)
    accessibility_tree: str = ""


class BrowserManager:
    """Manages a Playwright browser instance for the MCP server.

    Usage::

        mgr = BrowserManager()
        await mgr.ensure_running()
        page = await mgr.new_page("http://localhost:3000")
        screenshot = await mgr.take_screenshot(page)
        await mgr.close()
    """

    def __init__(self) -> None:
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._browser_type = os.getenv("BROWSER", "chromium")
        self._headless = os.getenv("HEADLESS", "true").lower() == "true"
        self._timeout = int(os.getenv("DEFAULT_TIMEOUT", "30000"))

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def ensure_running(self) -> None:
        """Start the browser if it isn't already running."""
        if self._browser and self._browser.is_connected():
            return

        self._playwright = await async_playwright().start()

        launcher = getattr(self._playwright, self._browser_type)
        self._browser = await launcher.launch(headless=self._headless)
        self._context = await self._browser.new_context(
            viewport={"width": 1280, "height": 720},
            device_scale_factor=1,
        )
        self._context.set_default_timeout(self._timeout)

    async def close(self) -> None:
        """Shut down the browser and Playwright."""
        if self._context:
            await self._context.close()
            self._context = None
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    # ------------------------------------------------------------------
    # Page helpers
    # ------------------------------------------------------------------

    async def new_page(
        self,
        url: str,
        viewport_width: int = 1280,
        viewport_height: int = 720,
        wait_until: str = "networkidle",
    ) -> Page:
        """Create a new page, navigate to *url*, and wait for it to load.

        Parameters
        ----------
        url:
            The URL to navigate to (e.g. ``http://localhost:3000``).
        viewport_width / viewport_height:
            Override the default 1280×720 viewport for this page.
        wait_until:
            Playwright load-state: ``"load"``, ``"domcontentloaded"``, or
            ``"networkidle"`` (default).
        """
        await self.ensure_running()
        assert self._context is not None

        page = await self._context.new_page()
        await page.set_viewport_size(
            {"width": viewport_width, "height": viewport_height}
        )

        # Collect console messages while loading
        console_messages: list[ConsoleMessage] = []
        page.on(
            "console",
            lambda msg: console_messages.append(
                ConsoleMessage(
                    type=msg.type,
                    text=msg.text,
                    location=f"{msg.location.get('url', '')}:{msg.location.get('lineNumber', '')}",
                )
            ),
        )

        try:
            await page.goto(url, wait_until=wait_until, timeout=self._timeout)
        except Exception:
            # Even on timeout / net error we still want the screenshot
            pass

        # Stash messages on the page object for later retrieval
        page._console_messages = console_messages  # type: ignore[attr-defined]
        return page

    # ------------------------------------------------------------------
    # Screenshot helpers
    # ------------------------------------------------------------------

    async def take_screenshot(
        self, page: Page, *, full_page: bool = False
    ) -> str:
        """Return a base64-encoded PNG screenshot of the page.

        Parameters
        ----------
        page:
            A Playwright ``Page`` object (from ``new_page``).
        full_page:
            If ``True``, capture the entire scrollable area.  Otherwise
            capture only the current viewport (default).
        """
        png_bytes = await page.screenshot(full_page=full_page, type="png")
        return base64.b64encode(png_bytes).decode()

    async def screenshot_element(self, page: Page, selector: str) -> str:
        """Return a base64-encoded PNG screenshot of a single element.

        Parameters
        ----------
        selector:
            A CSS selector (e.g. ``"#app"``, ``".hero-banner"``,
            ``"button[type=submit]"``).
        """
        element = await page.wait_for_selector(selector, timeout=self._timeout)
        if element is None:
            raise ValueError(f"Element not found: {selector}")
        png_bytes = await element.screenshot(type="png")
        return base64.b64encode(png_bytes).decode()

    # ------------------------------------------------------------------
    # Interaction helpers
    # ------------------------------------------------------------------

    async def click(self, page: Page, selector: str) -> str:
        """Click an element and return a screenshot after the click.

        Waits for network to settle after clicking so SPAs have time to
        re-render.
        """
        await page.click(selector, timeout=self._timeout)
        await page.wait_for_load_state("networkidle")
        return await self.take_screenshot(page)

    async def fill(self, page: Page, selector: str, text: str) -> str:
        """Fill a text input and return a screenshot after typing.

        Clears the input first, then types the given *text*.
        """
        await page.fill(selector, text, timeout=self._timeout)
        return await self.take_screenshot(page)

    async def select_option(
        self, page: Page, selector: str, value: str
    ) -> str:
        """Select an <option> in a <select> element by value."""
        await page.select_option(selector, value, timeout=self._timeout)
        return await self.take_screenshot(page)

    async def hover(self, page: Page, selector: str) -> str:
        """Hover over an element and return a screenshot (useful for tooltips/menus)."""
        await page.hover(selector, timeout=self._timeout)
        await asyncio.sleep(0.3)  # let CSS transitions finish
        return await self.take_screenshot(page)

    # ------------------------------------------------------------------
    # Inspection helpers
    # ------------------------------------------------------------------

    async def get_accessibility_tree(self, page: Page) -> str:
        """Return a text-formatted accessibility tree of the page.

        This is a compact, human-readable representation of every
        accessible element on the page — useful for understanding page
        structure even without seeing the screenshot.
        """
        snapshot = await page.accessibility.snapshot()  # type: ignore[union-attr]
        if snapshot is None:
            return "(empty accessibility tree)"
        return _format_a11y_node(snapshot)

    async def get_page_snapshot(
        self, page: Page, *, full_page: bool = False
    ) -> PageSnapshot:
        """Capture everything about a page in one call."""
        screenshot = await self.take_screenshot(page, full_page=full_page)
        a11y = await self.get_accessibility_tree(page)
        console: list[ConsoleMessage] = getattr(page, "_console_messages", [])
        return PageSnapshot(
            url=page.url,
            title=await page.title(),
            screenshot_png_base64=screenshot,
            console_messages=console,
            accessibility_tree=a11y,
        )

    async def evaluate_js(self, page: Page, expression: str) -> str:
        """Run arbitrary JavaScript in the page and return the result as a string."""
        result = await page.evaluate(expression)
        return str(result)


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------

def _format_a11y_node(node: dict, indent: int = 0) -> str:
    """Recursively format a Playwright accessibility snapshot node."""
    parts: list[str] = []
    prefix = "  " * indent
    role = node.get("role", "")
    name = node.get("name", "")
    value = node.get("value", "")

    label = role
    if name:
        label += f' "{name}"'
    if value:
        label += f" value={value}"

    # Include useful states
    for key in ("checked", "disabled", "expanded", "pressed", "selected", "level"):
        if key in node:
            label += f" {key}={node[key]}"

    parts.append(f"{prefix}- {label}")
    for child in node.get("children", []):
        parts.append(_format_a11y_node(child, indent + 1))
    return "\n".join(parts)
