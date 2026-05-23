# gem_scraper/browser.py
# ---------------------------------------------------------------------------
# BrowserEngine — wraps Playwright's async API with:
#   • Randomised User-Agent rotation
#   • Anti-fingerprinting stealth patches (navigator, WebGL, canvas noise)
#   • Persistent context for cookie/session re-use across pages
#   • Human-like random delays between every page interaction
# ---------------------------------------------------------------------------

import random
import asyncio
from typing import Optional

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    Playwright,
)

from gem_scraper.config import (
    HEADLESS,
    BROWSER_CHANNEL,
    VIEWPORT,
    USER_AGENTS,
    DELAY_MIN,
    DELAY_MAX,
    NAV_TIMEOUT_MS,
    ELEMENT_TIMEOUT_MS,
)
from gem_scraper.logger import logger


# ---------------------------------------------------------------------------
# JavaScript injected into every page to defeat basic bot-detection probes
# ---------------------------------------------------------------------------
STEALTH_JS = """
// ── 1. Hide webdriver flag ────────────────────────────────────────────────
Object.defineProperty(navigator, 'webdriver', {
    get: () => undefined,
    configurable: true
});

// ── 2. Spoof languages & platform ────────────────────────────────────────
Object.defineProperty(navigator, 'languages', {
    get: () => ['en-US', 'en'],
    configurable: true
});
Object.defineProperty(navigator, 'platform', {
    get: () => 'Win32',
    configurable: true
});

// ── 3. Fake plugins array (non-empty = real browser) ─────────────────────
Object.defineProperty(navigator, 'plugins', {
    get: () => [1, 2, 3, 4, 5],
    configurable: true
});

// ── 4. Chrome runtime stub (headless Chrome lacks this) ──────────────────
window.chrome = { runtime: {} };

// ── 5. Canvas fingerprint noise ──────────────────────────────────────────
(function () {
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function (type, ...args) {
        const ctx = this.getContext('2d');
        if (ctx) {
            const imageData = ctx.getImageData(0, 0, this.width, this.height);
            for (let i = 0; i < imageData.data.length; i += 100) {
                imageData.data[i] ^= Math.floor(Math.random() * 5);
            }
            ctx.putImageData(imageData, 0, 0);
        }
        return origToDataURL.apply(this, [type, ...args]);
    };
})();

// ── 6. WebGL vendor/renderer spoof ───────────────────────────────────────
(function () {
    const getParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function (parameter) {
        if (parameter === 37445) return 'Intel Inc.';
        if (parameter === 37446) return 'Intel Iris OpenGL Engine';
        return getParameter.apply(this, [parameter]);
    };
})();
"""


class BrowserEngine:
    """
    Manages the Playwright browser lifecycle.

    Typical usage (async context manager):

        async with BrowserEngine() as engine:
            page = await engine.new_page()
            await engine.goto(page, "https://example.com")
    """

    def __init__(self) -> None:
        self._playwright: Optional[Playwright]     = None
        self._browser:    Optional[Browser]        = None
        self._context:    Optional[BrowserContext] = None
        self._user_agent: str                      = random.choice(USER_AGENTS)

    # ── Lifecycle ────────────────────────────────────────────────────────────

    async def __aenter__(self) -> "BrowserEngine":
        await self.initialize()
        return self

    async def __aexit__(self, *_) -> None:
        await self.close()

    async def initialize(self) -> None:
        """
        Launch Playwright Chromium with stealth settings and create a
        persistent browser context.
        """
        logger.info("Launching browser ...")
        self._user_agent = random.choice(USER_AGENTS)
        logger.debug(f"Selected User-Agent: {self._user_agent}")

        self._playwright = await async_playwright().start()

        # ── Launch browser ────────────────────────────────────────────────
        self._browser = await self._playwright.chromium.launch(
            headless=HEADLESS,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-infobars",
                "--disable-extensions",
                "--disable-gpu",
                "--window-size=1366,768",
            ],
        )

        # ── Create context with full browser-like headers ─────────────────
        self._context = await self._browser.new_context(
            user_agent=self._user_agent,
            viewport=VIEWPORT,
            locale="en-US",
            timezone_id="Asia/Kolkata",
            java_script_enabled=True,
            accept_downloads=True,
            # Mimic real accept headers
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Accept-Encoding": "gzip, deflate, br",
                "DNT": "1",
                "Upgrade-Insecure-Requests": "1",
            },
        )

        # ── Inject stealth JS before any script on the page runs ──────────
        await self._context.add_init_script(STEALTH_JS)

        logger.info("Browser context created with stealth patches applied.")

    async def close(self) -> None:
        """Gracefully close context, browser, and Playwright."""
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        logger.info("Browser closed.")

    # ── Page helpers ─────────────────────────────────────────────────────────

    async def new_page(self) -> Page:
        """Open a fresh page in the existing browser context."""
        page = await self._context.new_page()
        # Set a generous default timeout for all actions on this page
        page.set_default_timeout(ELEMENT_TIMEOUT_MS)
        return page

    async def goto(
        self,
        page: Page,
        url: str,
        wait_until: str = "domcontentloaded",
    ) -> None:
        """
        Navigate to *url* and wait for the network to settle.
        Retries once on timeout before raising.
        """
        logger.debug(f"Navigating → {url}")
        try:
            await page.goto(url, wait_until=wait_until, timeout=NAV_TIMEOUT_MS)
        except Exception as exc:
            logger.warning(f"First navigation attempt failed ({exc}). Retrying ...")
            await self.human_delay()
            await page.goto(url, wait_until=wait_until, timeout=NAV_TIMEOUT_MS)

    # ── Anti-detection helpers ────────────────────────────────────────────────

    @staticmethod
    async def human_delay(
        min_sec: float = DELAY_MIN,
        max_sec: float = DELAY_MAX,
    ) -> None:
        """
        Sleep for a random duration in [min_sec, max_sec] to simulate
        human browsing cadence and avoid rate-limiting.
        """
        delay = random.uniform(min_sec, max_sec)
        logger.debug(f"Human delay: {delay:.2f}s")
        await asyncio.sleep(delay)

    @staticmethod
    async def human_type(page: Page, selector: str, text: str) -> None:
        """
        Type text into an input field one character at a time with random
        inter-keystroke delays, mimicking human typing speed.
        """
        element = page.locator(selector)
        await element.click()
        for char in text:
            await element.press(char)
            await asyncio.sleep(random.uniform(0.05, 0.18))

    def rotate_user_agent(self) -> str:
        """Pick a new random User-Agent (call before opening a new context)."""
        self._user_agent = random.choice(USER_AGENTS)
        logger.debug(f"Rotated User-Agent -> {self._user_agent}")
        return self._user_agent
