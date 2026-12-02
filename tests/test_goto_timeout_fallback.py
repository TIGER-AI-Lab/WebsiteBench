"""Tests for committed-navigation checks on goto timeout fallbacks (#55)."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import sys
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HARBOR_ROOT = ROOT / "tasks" / "medium" / "tests"
_CACHED_MODULES: tuple[Any, Any, Any] | None = None


def _load_harbor_modules() -> tuple[Any, Any, Any]:
    """Import tasks/medium verifier modules without polluting host websitebench."""
    global _CACHED_MODULES
    if _CACHED_MODULES is not None:
        return _CACHED_MODULES

    saved_modules = {
        name: mod
        for name, mod in list(sys.modules.items())
        if name == "websitebench" or name.startswith("websitebench.")
    }
    stubs: dict[str, types.ModuleType] = {}
    for mod_name in (
        "PIL",
        "PIL.Image",
        "numpy",
        "skimage",
        "skimage.metrics",
        "playwright",
        "playwright.sync_api",
        "browser_use",
    ):
        if mod_name not in sys.modules:
            stub = types.ModuleType(mod_name)
            if mod_name == "playwright.sync_api":
                stub.Error = RuntimeError
                stub.sync_playwright = None
            elif mod_name == "browser_use":
                stub.BrowserSession = object
            stubs[mod_name] = stub

    for name in list(saved_modules):
        sys.modules.pop(name, None)
    sys.modules.update(stubs)
    harbor_path = str(HARBOR_ROOT)
    sys.path.insert(0, harbor_path)
    try:
        dsl = importlib.import_module("websitebench.harbor.dsl")
        capture = importlib.import_module("websitebench.harbor.capture")
        adapter = importlib.import_module("websitebench.harbor.browser_use_adapter")
        _CACHED_MODULES = (dsl, capture, adapter)
        return _CACHED_MODULES
    finally:
        if harbor_path in sys.path:
            sys.path.remove(harbor_path)
        for name in list(sys.modules):
            if name == "websitebench" or name.startswith("websitebench."):
                sys.modules.pop(name, None)
        for name in stubs:
            sys.modules.pop(name, None)
        sys.modules.update(saved_modules)


class _FakeFrame:
    def __init__(self, url: str = "", parent_frame: Any = None) -> None:
        self.url = url
        self.parent_frame = parent_frame


class _FakePlaywrightPage:
    """Minimal Playwright Page double supporting optional framenavigated events."""

    def __init__(
        self,
        url: str,
        *,
        with_events: bool = True,
        on_goto: Any = None,
    ) -> None:
        self.url = url
        self.main_frame = _FakeFrame(url=url)
        self._on_goto = on_goto
        self.goto_calls: list[str] = []
        self.wait_calls: list[str] = []
        self._listeners: dict[str, list[Any]] = {}
        if with_events:
            self.on = self._on
            self.remove_listener = self._remove_listener

    def _on(self, event: str, handler: Any) -> None:
        self._listeners.setdefault(event, []).append(handler)

    def _remove_listener(self, event: str, handler: Any) -> None:
        handlers = self._listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, payload: Any) -> None:
        for handler in list(self._listeners.get(event, [])):
            handler(payload)

    def goto(self, url: str, *, wait_until: str, timeout: int) -> None:
        self.goto_calls.append(url)
        if self._on_goto is not None:
            self._on_goto(self, url, wait_until, timeout)
            return
        raise TimeoutError(f"Page.goto: Timeout {timeout}ms exceeded.")

    def wait_for_load_state(self, state: str, *, timeout: int) -> None:
        self.wait_calls.append(state)


class _FakeCdpRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, Any] = {}

    def register(self, method: str, handler: Any) -> None:
        self._handlers[method] = handler

    def unregister(self, method: str) -> None:
        self._handlers.pop(method, None)


class _FakeCdpNetwork:
    async def enable(self, _params: dict[str, Any], *, session_id: str) -> None:
        _ = session_id


class _FakeCdpClient:
    def __init__(self) -> None:
        self._event_registry = _FakeCdpRegistry()
        self.send = SimpleNamespace(Network=_FakeCdpNetwork())


class _FakeAdapterPage:
    def __init__(self, url: str, *, ready_state: str = "complete") -> None:
        self._url = url
        self._ready_state = ready_state

    @property
    async def session_id(self) -> str:
        return "session-1"

    async def get_url(self) -> str:
        return self._url

    async def evaluate(self, _script: str, _payload: Any) -> str:
        return json.dumps({"state": self._ready_state})


class DslGotoTimeoutFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dsl, self.capture, self.adapter = _load_harbor_modules()

    def test_stale_same_origin_page_raises_navigation_timeout_naming_route(
        self,
    ) -> None:
        page = _FakePlaywrightPage("http://127.0.0.1:8000/cart")
        with self.assertRaises(self.dsl.DslExecutionError) as ctx:
            self.dsl._goto_networkidle_or_loaded(
                page,
                "http://127.0.0.1:8000/slow/checkout",
                deadline=time.monotonic() + 10.0,
                timeout_ms=2000,
            )
        self.assertIn("navigation timeout", str(ctx.exception).lower())
        self.assertIn("/slow/checkout", str(ctx.exception))
        self.assertEqual(page.wait_calls, [])
        self.assertEqual(page._listeners.get("framenavigated", []), [])

    def test_stale_same_origin_page_without_event_api_still_rejected(self) -> None:
        page = _FakePlaywrightPage(
            "http://127.0.0.1:8000/cart",
            with_events=False,
        )
        with self.assertRaises(self.dsl.DslExecutionError) as ctx:
            self.dsl._goto_networkidle_or_loaded(
                page,
                "http://127.0.0.1:8000/slow/checkout?step=2",
                deadline=time.monotonic() + 10.0,
                timeout_ms=2000,
            )
        self.assertIn("/slow/checkout?step=2", str(ctx.exception))
        self.assertEqual(page.wait_calls, [])

    def test_committed_target_url_accepts_fallback_ignoring_fragment(self) -> None:
        def commit_then_timeout(
            page: _FakePlaywrightPage,
            _url: str,
            _wait_until: str,
            timeout: int,
        ) -> None:
            page.url = "http://127.0.0.1:8000/slow/checkout#summary"
            page.main_frame.url = page.url
            page.emit("framenavigated", page.main_frame)
            raise TimeoutError(f"Page.goto: Timeout {timeout}ms exceeded.")

        page = _FakePlaywrightPage(
            "http://127.0.0.1:8000/cart",
            on_goto=commit_then_timeout,
        )
        self.dsl._goto_networkidle_or_loaded(
            page,
            "http://127.0.0.1:8000/slow/checkout",
            deadline=time.monotonic() + 10.0,
            timeout_ms=2000,
        )
        self.assertEqual(page.wait_calls, ["domcontentloaded"])
        self.assertEqual(page._listeners.get("framenavigated", []), [])

    def test_committed_root_url_matches_trailing_slash(self) -> None:
        def commit_root(
            page: _FakePlaywrightPage,
            _url: str,
            _wait_until: str,
            timeout: int,
        ) -> None:
            page.url = "http://127.0.0.1:8000/"
            page.main_frame.url = page.url
            page.emit("framenavigated", page.main_frame)
            raise TimeoutError(f"Page.goto: Timeout {timeout}ms exceeded.")

        page = _FakePlaywrightPage("about:blank", on_goto=commit_root)
        self.dsl._goto_networkidle_or_loaded(
            page,
            "http://127.0.0.1:8000",
            deadline=time.monotonic() + 10.0,
            timeout_ms=2000,
        )
        self.assertEqual(page.wait_calls, ["domcontentloaded"])

    def test_same_url_uncommitted_timeout_rejected_even_with_subframe_event(
        self,
    ) -> None:
        def iframe_only_then_timeout(
            page: _FakePlaywrightPage,
            _url: str,
            _wait_until: str,
            timeout: int,
        ) -> None:
            iframe = _FakeFrame(
                url="http://127.0.0.1:8000/embed",
                parent_frame=page.main_frame,
            )
            page.emit("framenavigated", iframe)
            raise TimeoutError(f"Page.goto: Timeout {timeout}ms exceeded.")

        page = _FakePlaywrightPage(
            "http://127.0.0.1:8000/cart",
            on_goto=iframe_only_then_timeout,
        )
        with self.assertRaises(self.dsl.DslExecutionError) as ctx:
            self.dsl._goto_networkidle_or_loaded(
                page,
                "http://127.0.0.1:8000/cart",
                deadline=time.monotonic() + 10.0,
                timeout_ms=2000,
            )
        self.assertIn("/cart", str(ctx.exception))
        self.assertEqual(page.wait_calls, [])

    def test_query_mismatch_rejected(self) -> None:
        page = _FakePlaywrightPage(
            "http://127.0.0.1:8000/search?q=old",
            with_events=False,
        )
        with self.assertRaises(self.dsl.DslExecutionError) as ctx:
            self.dsl._goto_networkidle_or_loaded(
                page,
                "http://127.0.0.1:8000/search?q=new",
                deadline=time.monotonic() + 10.0,
                timeout_ms=2000,
            )
        self.assertIn("/search?q=new", str(ctx.exception))


class CaptureGotoTimeoutFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dsl, self.capture, self.adapter = _load_harbor_modules()

    def test_capture_rejects_stale_same_origin_page(self) -> None:
        page = _FakePlaywrightPage("http://127.0.0.1:8000/cart")
        err = TimeoutError("Page.goto: Timeout 2000ms exceeded.")
        accepted = self.capture._loaded_same_origin_document_after_goto_timeout(
            page,
            "http://127.0.0.1:8000/slow/checkout",
            err,
            deadline=time.monotonic() + 10.0,
            timeout_ms=2000,
        )
        self.assertFalse(accepted)
        self.assertEqual(page.wait_calls, [])

    def test_capture_goto_reference_page_raises_route_timeout(self) -> None:
        page = _FakePlaywrightPage("http://127.0.0.1:8000/cart")
        with self.assertRaises(self.capture.ReferenceObservationError) as ctx:
            self.capture._goto_reference_page(
                page,
                "http://127.0.0.1:8000/slow/checkout",
                deadline=time.monotonic() + 10.0,
                timeout_ms=2000,
            )
        self.assertIn("navigation timeout", str(ctx.exception).lower())
        self.assertIn("/slow/checkout", str(ctx.exception))
        self.assertEqual(page._listeners.get("framenavigated", []), [])

    def test_capture_accepts_committed_target_url_ignoring_fragment(self) -> None:
        def commit_then_timeout(
            page: _FakePlaywrightPage,
            _url: str,
            _wait_until: str,
            timeout: int,
        ) -> None:
            page.url = "http://127.0.0.1:8000/slow/checkout#details"
            page.main_frame.url = page.url
            page.emit("framenavigated", page.main_frame)
            raise TimeoutError(f"Page.goto: Timeout {timeout}ms exceeded.")

        page = _FakePlaywrightPage(
            "http://127.0.0.1:8000/cart",
            on_goto=commit_then_timeout,
        )
        self.capture._goto_reference_page(
            page,
            "http://127.0.0.1:8000/slow/checkout",
            deadline=time.monotonic() + 10.0,
            timeout_ms=2000,
        )
        self.assertEqual(page.wait_calls, ["domcontentloaded"])

    def test_capture_rejects_uncommitted_same_url_timeout(self) -> None:
        page = _FakePlaywrightPage("http://127.0.0.1:8000/cart")
        err = TimeoutError("Page.goto: Timeout 2000ms exceeded.")
        accepted = self.capture._loaded_same_origin_document_after_goto_timeout(
            page,
            "http://127.0.0.1:8000/cart",
            err,
            deadline=time.monotonic() + 10.0,
            timeout_ms=2000,
            committed=False,
        )
        self.assertFalse(accepted)


class BrowserUseAdapterGotoTimeoutFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.dsl, self.capture, self.adapter = _load_harbor_modules()

    async def test_adapter_rejects_stale_same_origin_url(self) -> None:
        page = _FakeAdapterPage("http://127.0.0.1:8000/cart")
        accepted = await self.adapter._loaded_same_origin_document(
            page,
            "http://127.0.0.1:8000/slow/checkout",
            time.monotonic() + 5.0,
        )
        self.assertFalse(accepted)

    async def test_adapter_accepts_committed_url_ignoring_fragment(self) -> None:
        page = _FakeAdapterPage("http://127.0.0.1:8000/slow/checkout#top")
        accepted = await self.adapter._loaded_same_origin_document(
            page,
            "http://127.0.0.1:8000/slow/checkout",
            time.monotonic() + 5.0,
            committed_main_frame=True,
        )
        self.assertTrue(accepted)

    async def test_adapter_rejects_same_url_when_main_frame_did_not_commit(
        self,
    ) -> None:
        page = _FakeAdapterPage("http://127.0.0.1:8000/cart")
        accepted = await self.adapter._loaded_same_origin_document(
            page,
            "http://127.0.0.1:8000/cart",
            time.monotonic() + 5.0,
            committed_main_frame=False,
        )
        self.assertFalse(accepted)

    async def test_run_with_network_idle_tracks_cdp_main_frame_navigation(
        self,
    ) -> None:
        client = _FakeCdpClient()
        prior_events: list[str] = []

        async def prior_nav_handler(
            event: dict[str, Any], _session_id: Any = None
        ) -> None:
            prior_events.append(str(event.get("frame", {}).get("url", "")))

        client._event_registry.register("Page.frameNavigated", prior_nav_handler)
        session = SimpleNamespace(cdp_client=client)
        page = _FakeAdapterPage("http://127.0.0.1:8000/cart")
        actor = SimpleNamespace(page=page)

        # Case 1: Only a subframe navigates while a network request stays pending ->
        # main frame never committed, and prior handler is chained and restored.
        async def op_subframe_only() -> None:
            req_handler = client._event_registry._handlers["Network.requestWillBeSent"]
            nav_handler = client._event_registry._handlers["Page.frameNavigated"]
            await req_handler({"requestId": "req-1"}, "session-1")
            await nav_handler(
                {
                    "frame": {
                        "id": "sub-1",
                        "parentId": "main-1",
                        "url": "http://127.0.0.1:8000/iframe",
                    }
                },
                "session-1",
            )

        with self.assertRaises(self.adapter._NetworkIdleDeadline) as ctx_uncommitted:
            await self.adapter._run_with_network_idle(
                session,
                actor,
                op_subframe_only,
                time.monotonic() + 0.05,
            )
        self.assertFalse(ctx_uncommitted.exception.committed_main_frame)
        self.assertIs(
            client._event_registry._handlers.get("Page.frameNavigated"),
            prior_nav_handler,
        )
        self.assertEqual(prior_events, ["http://127.0.0.1:8000/iframe"])

        # Case 2: Main frame navigates (no parentId) while a subresource stays
        # pending -> committed_main_frame is True on the deadline exception.
        async def op_main_frame_commits() -> None:
            req_handler = client._event_registry._handlers["Network.requestWillBeSent"]
            nav_handler = client._event_registry._handlers["Page.frameNavigated"]
            await req_handler({"requestId": "req-2"}, "session-1")
            await nav_handler(
                {
                    "frame": {
                        "id": "main-1",
                        "url": "http://127.0.0.1:8000/slow/checkout",
                    }
                },
                "session-1",
            )

        with self.assertRaises(self.adapter._NetworkIdleDeadline) as ctx_committed:
            await self.adapter._run_with_network_idle(
                session,
                actor,
                op_main_frame_commits,
                time.monotonic() + 0.05,
            )
        self.assertTrue(ctx_committed.exception.committed_main_frame)
        self.assertEqual(
            ctx_committed.exception.committed_url,
            "http://127.0.0.1:8000/slow/checkout",
        )
        self.assertIs(
            client._event_registry._handlers.get("Page.frameNavigated"),
            prior_nav_handler,
        )

    async def test_run_with_network_idle_operation_timeout_tracks_commit_state(
        self,
    ) -> None:
        client = _FakeCdpClient()
        session = SimpleNamespace(cdp_client=client)
        page = _FakeAdapterPage("http://127.0.0.1:8000/cart")
        actor = SimpleNamespace(page=page)

        async def hung_goto() -> None:
            await asyncio.sleep(1.0)

        with self.assertRaises(self.adapter._NetworkIdleDeadline) as ctx:
            await self.adapter._run_with_network_idle(
                session,
                actor,
                hung_goto,
                time.monotonic() + 0.05,
            )
        self.assertEqual(ctx.exception.phase, "operation")
        self.assertFalse(ctx.exception.committed_main_frame)


class TaskCopyParityTests(unittest.TestCase):
    def test_all_task_verifier_copies_match(self) -> None:
        tasks_dir = ROOT / "tasks"
        for filename in ("dsl.py", "capture.py", "browser_use_adapter.py"):
            digests = {
                hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(
                    tasks_dir.glob(f"*/tests/websitebench/harbor/{filename}")
                )
            }
            self.assertEqual(
                len(digests),
                1,
                f"expected all task copies of {filename} to match identically",
            )


if __name__ == "__main__":
    unittest.main()
