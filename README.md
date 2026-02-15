# App Screenshot Tool

An **MCP server** that gives AI coding agents (GitHub Copilot, Claude, etc.) the ability to **see** and **interact with** web applications via Playwright.

## The Problem

When vibe-coding, the agent writes your UI but has no way to verify it visually.  It can't see broken layouts, wrong colors, missing elements, or JavaScript errors in the console.  This tool closes that feedback loop.

## What It Does

The server exposes MCP tools that let the agent:

| Tool | Returns | Purpose |
|------|---------|---------|
| `screenshot` | 🖼 PNG image | See the full page or viewport |
| `screenshot_element` | 🖼 PNG image | See a specific component |
| `get_page_info` | 📝 Text | Accessibility tree + console errors |
| `click_element` | 🖼 PNG image | Click a button/link and see result |
| `fill_input` | 🖼 PNG image | Type into a form field |
| `select_option` | 🖼 PNG image | Choose a dropdown option |
| `hover_element` | 🖼 PNG image | Trigger hover states/tooltips |
| `run_js` | 📝 Text + optional 🖼 | Execute JS in the page |
| `close_browser` | 📝 Text | Free resources |

Every tool description includes detailed usage guidance, parameter docs, and example invocations — the agent learns how to use the tools just by reading their descriptions.

## Quick Start

### 1. Install

```bash
cd d:\test\AppScreenshotTool
pip install -e .
playwright install chromium
```

### 2. Configure VS Code

The project includes a `.vscode/mcp.json` that VS Code picks up automatically.  If you want to use this tool across *all* your projects, add it to your **User Settings** instead:

**settings.json** (User)
```json
{
    "mcp": {
        "servers": {
            "app-screenshot-tool": {
                "command": "python",
                "args": ["-m", "app_screenshot_tool"],
                "env": {
                    "BROWSER": "chromium",
                    "HEADLESS": "true"
                }
            }
        }
    }
}
```

### 3. Use It

Once configured, Copilot (in Agent mode) will automatically discover the tools.  You can prompt it like:

> "Take a screenshot of http://localhost:3000 and tell me if the layout looks right."

> "Check if there are any console errors on the signup page."

> "Click the Submit button on http://localhost:3000/contact and show me what happens."

Or the agent will use the tools proactively as part of its workflow.

## Configuration

| Environment Variable | Default | Description |
|---------------------|---------|-------------|
| `BROWSER` | `chromium` | Browser engine: `chromium`, `firefox`, or `webkit` |
| `HEADLESS` | `true` | Set to `false` to see the browser window (debugging) |
| `DEFAULT_TIMEOUT` | `30000` | Max wait time in ms for page loads and element queries |

## How the Agent Documentation Works

Each tool registered with the MCP server has an extensive `description` field that acts as inline documentation.  When Copilot discovers the tools, it reads these descriptions and learns:

- **When** to use each tool
- **What parameters** to provide
- **What it gets back** (image vs. text)
- **Tips** for common scenarios
- **Example invocations** with JSON

This means the agent doesn't need a separate manual — the tool catalogue *is* the manual.

## Architecture

```
VS Code + Copilot
    │
    │  MCP (stdio transport)
    ▼
┌──────────────────────────────┐
│  app_screenshot_tool/server  │   MCP Server (Python)
│                              │
│  ┌────────────────────────┐  │
│  │  browser.py            │  │   Playwright automation
│  │  (BrowserManager)      │  │
│  └────────┬───────────────┘  │
└───────────┼──────────────────┘
            │
            ▼
     Chromium / Firefox / WebKit
            │
            ▼
     Your App (localhost:3000)
```

## Development

```bash
# Clone and install in dev mode
pip install -e .
playwright install chromium

# Run the server directly (for testing)
python -m app_screenshot_tool

# The server reads JSON-RPC from stdin and writes to stdout.
# In normal use, VS Code launches and manages it automatically.
```

## Troubleshooting

**"Browser not installed"** — Run `playwright install chromium` (or `firefox` / `webkit`).

**Timeout errors** — Increase `DEFAULT_TIMEOUT` or ensure your dev server is running before taking screenshots.

**Can't connect to localhost** — Make sure your dev server is started *before* calling screenshot tools.  The agent should start the server first (`npm run dev`, etc.) then call `screenshot`.

## License

MIT
