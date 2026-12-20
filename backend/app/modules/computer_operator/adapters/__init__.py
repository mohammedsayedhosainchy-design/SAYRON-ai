"""Platform and browser adapters for Stage 8 Computer Operator Engine."""

from app.modules.computer_operator.adapters.base import (
    BrowserAutomationAdapter,
    ComputerPlatformAdapter,
)
from app.modules.computer_operator.adapters.windows import (
    WindowsBrowserAdapter,
    WindowsPlatformAdapter,
    validate_browser_url,
    validate_download_url,
)

__all__ = [
    "BrowserAutomationAdapter",
    "ComputerPlatformAdapter",
    "WindowsBrowserAdapter",
    "WindowsPlatformAdapter",
    "validate_browser_url",
    "validate_download_url",
]
