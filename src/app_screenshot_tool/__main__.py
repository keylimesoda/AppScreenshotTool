"""Allow running the package as a module: python -m app_screenshot_tool"""
from .server import main
import asyncio

asyncio.run(main())
