"""MCP Server — App Screenshot Tool.

This server exposes browser-automation tools over the Model Context
Protocol so that AI coding agents (e.g. GitHub Copilot in VS Code) can
visually inspect and interact with web applications they are building.

Start the server
----------------
    python -m app_screenshot_tool.server

The server communicates over **stdio** (the default MCP transport) — it
reads JSON-RPC from stdin and writes responses to stdout.  VS Code's MCP
client launches it automatically based on ``.vscode/mcp.json``.

Environment variables
---------------------
BROWSER          chromium | firefox | webkit  (default: chromium)
HEADLESS         true | false                 (default: true)
DEFAULT_TIMEOUT  milliseconds                 (default: 30000)
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    ImageContent,
    TextContent,
    Tool,
)

from .browser import BrowserManager, ConsoleMessage

# ---------------------------------------------------------------------------
# Logging — writes to stderr so it doesn't interfere with stdio transport
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("app_screenshot_tool")

# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------
browser_mgr = BrowserManager()
# Cache of open pages keyed by URL so tools can reference them across calls
_open_pages: dict[str, Any] = {}

# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------
server = Server("app-screenshot-tool")


# ===================================================================
# TOOL CATALOGUE
# Each tool has a detailed description designed to teach the agent
# *when* and *how* to use it, including example invocations.
# ===================================================================

TOOLS: list[Tool] = [
    # --------------------------------------------------------------- #
    # 1. screenshot                                                    #
    # --------------------------------------------------------------- #
    Tool(
        name="screenshot",
        description="""\
Take a screenshot of a web page and return it as an image.

**When to use:** After starting a dev server, deploying a change, or
whenever you need to visually verify that the UI looks correct.

**What you get back:** A PNG image of the page (viewport-sized by
default, or full-page scrollable).  You can look at this image to
check layout, styling, content, and overall correctness.

**Parameters:**
- `url` (required) — The full URL to visit, e.g.
  `http://localhost:3000` or `http://localhost:5173/about`.
- `full_page` (optional, default false) — Set to `true` to capture
  the entire scrollable page instead of just the visible viewport.
- `viewport_width` (optional, default 1280) — Viewport width in px.
- `viewport_height` (optional, default 720) — Viewport height in px.

**Example invocation:**
```json
{"url": "http://localhost:3000", "full_page": true}
```

**Tips:**
- If the page shows a loading spinner, try again after a short delay.
- Use `viewport_width: 375, viewport_height: 812` to simulate an
  iPhone-sized screen for responsive testing.
- If you only need to inspect one component, prefer
  `screenshot_element` instead (faster, less noise).
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to navigate to and screenshot. Must be a full URL including scheme (http:// or https://).",
                },
                "full_page": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, capture the entire scrollable page. If false (default), capture only the visible viewport.",
                },
                "viewport_width": {
                    "type": "integer",
                    "default": 1280,
                    "description": "The viewport width in pixels. Change this to test responsive layouts.",
                },
                "viewport_height": {
                    "type": "integer",
                    "default": 720,
                    "description": "The viewport height in pixels.",
                },
            },
            "required": ["url"],
        },
    ),
    # --------------------------------------------------------------- #
    # 2. screenshot_element                                            #
    # --------------------------------------------------------------- #
    Tool(
        name="screenshot_element",
        description="""\
Take a screenshot of a single HTML element identified by a CSS selector.

**When to use:** When you want to inspect a specific component — a
button, a card, a navigation bar — without seeing the full page.
This gives you a tightly-cropped image of just that element.

**Parameters:**
- `url` (required) — The page URL.
- `selector` (required) — A CSS selector that uniquely identifies the
  element, e.g. `"#login-form"`, `".navbar"`,
  `"button[data-testid='submit']"`.

**Example invocation:**
```json
{"url": "http://localhost:3000", "selector": "#hero-section"}
```

**Tips:**
- Use IDs or data-testid attributes for the most reliable selectors.
- If the selector matches multiple elements, only the first is used.
- If the element isn't found within the timeout, an error is returned.
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to navigate to.",
                },
                "selector": {
                    "type": "string",
                    "description": 'A CSS selector for the element to screenshot (e.g. "#app", ".card:first-child").',
                },
            },
            "required": ["url", "selector"],
        },
    ),
    # --------------------------------------------------------------- #
    # 3. get_page_info                                                 #
    # --------------------------------------------------------------- #
    Tool(
        name="get_page_info",
        description="""\
Get a comprehensive text summary of a web page: its title, URL, the
full accessibility tree, and any browser console messages (errors,
warnings, logs).

**When to use:**
- To understand the *structure* of the page without needing an image.
- To check for JavaScript console errors after loading or interacting.
- To verify that accessibility labels and roles are correct.
- As a cheaper/faster alternative to `screenshot` when you just need
  to know what elements exist on the page.

**What you get back (text):**
```
Page: My App — http://localhost:3000

=== Console Messages ===
[error] Uncaught TypeError: ... (main.js:42)
[warning] React does not recognize... (react-dom.js:1)

=== Accessibility Tree ===
- WebArea "My App"
  - navigation "Main"
    - link "Home"
    - link "About"
  - main
    - heading "Welcome" level=1
    - button "Get Started"
```

**Parameters:**
- `url` (required) — The page URL.

**Example invocation:**
```json
{"url": "http://localhost:3000"}
```

**Tips:**
- Combine with `screenshot` for a full picture: the image shows
  *visual* correctness, the page info shows *structural* correctness
  and any runtime errors.
- Console errors are critical — if you see `Uncaught TypeError` or
  similar, there is a bug to fix.
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to navigate to and inspect.",
                },
            },
            "required": ["url"],
        },
    ),
    # --------------------------------------------------------------- #
    # 4. click_element                                                 #
    # --------------------------------------------------------------- #
    Tool(
        name="click_element",
        description="""\
Click an element on the page and return a screenshot of the result.

**When to use:** To test interactive behavior — clicking buttons,
links, toggles, tabs, etc. — and see what happens visually.

**Parameters:**
- `url` (required) — The page URL to navigate to first.
- `selector` (required) — CSS selector of the element to click.

**Example invocation:**
```json
{"url": "http://localhost:3000", "selector": "button.submit"}
```

**What happens:**
1. The page is loaded (or reused if already open).
2. The element matching `selector` is clicked.
3. The tool waits for the network to settle (SPA re-renders, API
   calls, etc.).
4. A screenshot of the resulting page state is returned.

**Tips:**
- This is great for testing form submissions, navigation, modals, and
  dropdown menus.
- If you need to fill in a form first, use `fill_input` before
  calling `click_element`.
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The page URL.",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the element to click.",
                },
            },
            "required": ["url", "selector"],
        },
    ),
    # --------------------------------------------------------------- #
    # 5. fill_input                                                    #
    # --------------------------------------------------------------- #
    Tool(
        name="fill_input",
        description="""\
Type text into an input field and return a screenshot showing the
result.

**When to use:** To test forms — fill in text inputs, search bars,
textareas, etc.

**Parameters:**
- `url` (required) — The page URL.
- `selector` (required) — CSS selector of the input element.
- `text` (required) — The text to type into the input. The input is
  cleared first, then the text is entered.

**Example invocation:**
```json
{
  "url": "http://localhost:3000/login",
  "selector": "input[name='email']",
  "text": "user@example.com"
}
```

**Tips:**
- After filling all fields, use `click_element` on the submit button
  to test the full form flow.
- For `<select>` elements, use `select_option` instead.
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The page URL.",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the input element.",
                },
                "text": {
                    "type": "string",
                    "description": "The text to type into the input field (clears existing content first).",
                },
            },
            "required": ["url", "selector", "text"],
        },
    ),
    # --------------------------------------------------------------- #
    # 6. select_option                                                 #
    # --------------------------------------------------------------- #
    Tool(
        name="select_option",
        description="""\
Select an option from a <select> dropdown and return a screenshot.

**Parameters:**
- `url` (required) — The page URL.
- `selector` (required) — CSS selector of the `<select>` element.
- `value` (required) — The `value` attribute of the `<option>` to
  select.

**Example invocation:**
```json
{
  "url": "http://localhost:3000/settings",
  "selector": "#theme-select",
  "value": "dark"
}
```
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The page URL.",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the <select> element.",
                },
                "value": {
                    "type": "string",
                    "description": "The value attribute of the <option> to select.",
                },
            },
            "required": ["url", "selector", "value"],
        },
    ),
    # --------------------------------------------------------------- #
    # 7. hover_element                                                 #
    # --------------------------------------------------------------- #
    Tool(
        name="hover_element",
        description="""\
Hover the mouse over an element and return a screenshot. Useful for
inspecting tooltips, dropdown menus, and CSS :hover states.

**Parameters:**
- `url` (required) — The page URL.
- `selector` (required) — CSS selector of the element to hover over.

**Example invocation:**
```json
{"url": "http://localhost:3000", "selector": ".tooltip-trigger"}
```
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The page URL.",
                },
                "selector": {
                    "type": "string",
                    "description": "CSS selector of the element to hover over.",
                },
            },
            "required": ["url", "selector"],
        },
    ),
    # --------------------------------------------------------------- #
    # 8. run_js                                                        #
    # --------------------------------------------------------------- #
    Tool(
        name="run_js",
        description="""\
Execute a JavaScript expression in the page and return the result as
text. Optionally returns a screenshot of the page after execution.

**When to use:**
- To read computed styles, localStorage, sessionStorage, cookies.
- To call application-level JS functions to check state.
- To programmatically scroll or manipulate the DOM.
- To measure element dimensions or positions.

**Parameters:**
- `url` (required) — The page URL.
- `expression` (required) — A JavaScript expression to evaluate. To
  return a value, make the expression evaluate to it (e.g.
  `document.title` or `JSON.stringify(localStorage)`).
- `screenshot_after` (optional, default false) — Return a screenshot
  of the page after the JS runs.

**Example invocations:**
```json
{"url": "http://localhost:3000", "expression": "document.title"}
```
```json
{
  "url": "http://localhost:3000",
  "expression": "window.scrollTo(0, document.body.scrollHeight)",
  "screenshot_after": true
}
```

**Tips:**
- Use `JSON.stringify(...)` when returning objects/arrays so the
  result is readable.
""",
        inputSchema={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The page URL.",
                },
                "expression": {
                    "type": "string",
                    "description": "JavaScript expression to evaluate in the page context.",
                },
                "screenshot_after": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, also return a screenshot of the page after running the JS.",
                },
            },
            "required": ["url", "expression"],
        },
    ),
    # --------------------------------------------------------------- #
    # 9. close_browser                                                 #
    # --------------------------------------------------------------- #
    Tool(
        name="close_browser",
        description="""\
Close the browser and release all resources.

**When to use:** When you are done inspecting the app and want to
free memory.  The browser will be re-launched automatically on the
next tool call, so this is safe to call at any time.

**Parameters:** None.

**Example invocation:**
```json
{}
```
""",
        inputSchema={
            "type": "object",
            "properties": {},
        },
    ),
]


# ===================================================================
# TOOL LISTING
# ===================================================================

@server.list_tools()
async def list_tools() -> list[Tool]:
    """Return all available tools with their descriptions.

    The descriptions are intentionally verbose — they serve as
    inline documentation so the calling agent understands when and
    how to use each tool.
    """
    return TOOLS


# ===================================================================
# TOOL DISPATCH
# ===================================================================

@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent | ImageContent]:
    """Route a tool call to the appropriate handler."""
    logger.info("Tool call: %s(%s)", name, json.dumps(arguments, default=str))

    try:
        if name == "screenshot":
            return await _handle_screenshot(arguments)
        elif name == "screenshot_element":
            return await _handle_screenshot_element(arguments)
        elif name == "get_page_info":
            return await _handle_get_page_info(arguments)
        elif name == "click_element":
            return await _handle_click_element(arguments)
        elif name == "fill_input":
            return await _handle_fill_input(arguments)
        elif name == "select_option":
            return await _handle_select_option(arguments)
        elif name == "hover_element":
            return await _handle_hover_element(arguments)
        elif name == "run_js":
            return await _handle_run_js(arguments)
        elif name == "close_browser":
            return await _handle_close_browser()
        else:
            return [TextContent(type="text", text=f"Unknown tool: {name}")]
    except Exception as exc:
        logger.exception("Tool %s failed", name)
        return [TextContent(type="text", text=f"Error: {exc}")]


# ===================================================================
# HANDLER IMPLEMENTATIONS
# ===================================================================

async def _get_page(
    url: str,
    viewport_width: int = 1280,
    viewport_height: int = 720,
) -> Any:
    """Navigate to *url* (or reuse a cached page) and return the Page."""
    # Always create a fresh page to get a clean state
    page = await browser_mgr.new_page(
        url,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
    )
    # Close any previously cached page for this URL
    old = _open_pages.get(url)
    if old and not old.is_closed():
        await old.close()
    _open_pages[url] = page
    return page


async def _handle_screenshot(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    full_page = args.get("full_page", False)
    vw = args.get("viewport_width", 1280)
    vh = args.get("viewport_height", 720)

    page = await _get_page(url, vw, vh)
    b64 = await browser_mgr.take_screenshot(page, full_page=full_page)

    return [
        TextContent(type="text", text=f"Screenshot of {url} ({vw}×{vh}, full_page={full_page})"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_screenshot_element(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    selector = args["selector"]

    page = await _get_page(url)
    b64 = await browser_mgr.screenshot_element(page, selector)

    return [
        TextContent(type="text", text=f"Screenshot of element '{selector}' on {url}"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_get_page_info(args: dict) -> list[TextContent]:
    url = args["url"]
    page = await _get_page(url)
    snapshot = await browser_mgr.get_page_snapshot(page)

    lines = [
        f"Page: {snapshot.title} — {snapshot.url}",
        "",
    ]

    # Console messages
    lines.append("=== Console Messages ===")
    if snapshot.console_messages:
        for msg in snapshot.console_messages:
            lines.append(f"[{msg.type}] {msg.text} ({msg.location})")
    else:
        lines.append("(no console messages)")
    lines.append("")

    # Accessibility tree
    lines.append("=== Accessibility Tree ===")
    lines.append(snapshot.accessibility_tree or "(empty)")

    return [TextContent(type="text", text="\n".join(lines))]


async def _handle_click_element(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    selector = args["selector"]

    page = await _get_page(url)
    b64 = await browser_mgr.click(page, selector)

    return [
        TextContent(type="text", text=f"Clicked '{selector}' on {url}. Screenshot after click:"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_fill_input(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    selector = args["selector"]
    text = args["text"]

    page = await _get_page(url)
    b64 = await browser_mgr.fill(page, selector, text)

    return [
        TextContent(type="text", text=f"Filled '{selector}' with '{text}' on {url}. Screenshot:"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_select_option(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    selector = args["selector"]
    value = args["value"]

    page = await _get_page(url)
    b64 = await browser_mgr.select_option(page, selector, value)

    return [
        TextContent(type="text", text=f"Selected '{value}' in '{selector}' on {url}. Screenshot:"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_hover_element(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    selector = args["selector"]

    page = await _get_page(url)
    b64 = await browser_mgr.hover(page, selector)

    return [
        TextContent(type="text", text=f"Hovered over '{selector}' on {url}. Screenshot:"),
        ImageContent(type="image", mimeType="image/png", data=b64),
    ]


async def _handle_run_js(args: dict) -> list[TextContent | ImageContent]:
    url = args["url"]
    expression = args["expression"]
    screenshot_after = args.get("screenshot_after", False)

    page = await _get_page(url)
    result = await browser_mgr.evaluate_js(page, expression)

    response: list[TextContent | ImageContent] = [
        TextContent(type="text", text=f"JS result: {result}"),
    ]

    if screenshot_after:
        b64 = await browser_mgr.take_screenshot(page)
        response.append(
            ImageContent(type="image", mimeType="image/png", data=b64)
        )

    return response


async def _handle_close_browser() -> list[TextContent]:
    await browser_mgr.close()
    _open_pages.clear()
    return [TextContent(type="text", text="Browser closed.")]


# ===================================================================
# ENTRYPOINT
# ===================================================================

async def main() -> None:
    """Run the MCP server over stdio."""
    logger.info("Starting App Screenshot Tool MCP server")
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
