"""Offline tests for Browser Use selector parity with Playwright (Issue #57)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ADAPTER_PATH = ROOT / "tasks/medium/tests/websitebench/harbor/browser_use_adapter.py"


def _load_adapter():
    spec = importlib.util.spec_from_file_location(
        "_websitebench_browser_use_adapter_test", ADAPTER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    stubs: dict[str, types.ModuleType] = {}
    if "browser_use" not in sys.modules:
        bu = types.ModuleType("browser_use")
        bu.BrowserSession = object
        stubs["browser_use"] = bu
    with mock.patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


_NODE_DOM_HARNESS = r"""
const fs = require('fs');
const payload = JSON.parse(fs.readFileSync(0, 'utf8'));

class TextNode {
  constructor(value) {
    this.nodeType = 3;
    this.nodeValue = value;
    this.parentElement = null;
  }
}

class Element {
  constructor(tag, attrs = {}, children = []) {
    this.nodeType = 1;
    this.tagName = tag.toUpperCase();
    this.namespaceURI = 'http://www.w3.org/1999/xhtml';
    this.attrs = {};
    for (const [k, v] of Object.entries(attrs)) this.attrs[k.toLowerCase()] = String(v);
    this.childNodes = [];
    this.parentElement = null;
    this.value = this.attrs.value || '';
    this.checked = false;
    this.disabled = 'disabled' in this.attrs;
    this.readOnly = 'readonly' in this.attrs;
    this.clicked = 0;
    this.focused = false;
    this._order = 0;
    for (const child of children) {
      if (typeof child === 'string') {
        const tn = new TextNode(child);
        tn.parentElement = this;
        this.childNodes.push(tn);
      } else {
        child.parentElement = this;
        this.childNodes.push(child);
      }
    }
  }
  get id() { return this.attrs.id || ''; }
  get type() { return (this.attrs.type || (this.tagName === 'INPUT' ? 'text' : '')).toLowerCase(); }
  get children() { return this.childNodes.filter(c => c.nodeType === 1); }
  getAttribute(name) {
    const k = name.toLowerCase();
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name.toLowerCase()); }
  setAttribute(name, val) { this.attrs[name.toLowerCase()] = String(val); }
  get textContent() {
    return this.childNodes.map(c => c.nodeType === 3 ? c.nodeValue : c.textContent).join('');
  }
  get innerText() { return this.textContent; }
  get labels() {
    const out = [];
    for (const label of document.querySelectorAll('label')) {
      const f = label.getAttribute('for');
      if (f && f === this.id) out.push(label);
      else if (!f && label.contains(this)) out.push(label);
    }
    return out;
  }
  get control() {
    if (this.tagName !== 'LABEL') return null;
    const f = this.getAttribute('for');
    if (f) return document.getElementById(f);
    return this.querySelector('input:not([type="hidden"]),textarea,select,button');
  }
  contains(other) {
    let cur = other;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentElement;
    }
    return false;
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (cur.matches(sel)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  matches(sel) {
    const parts = sel.split(',').map(s => s.trim()).filter(Boolean);
    return parts.some(p => {
      if (p === '*' || p === 'body *') return true;
      const mAttrVal = p.match(/^\[([a-z0-9-]+)="([^"]*)"\]$/i);
      if (mAttrVal) return this.getAttribute(mAttrVal[1]) === mAttrVal[2];
      const mAttr = p.match(/^\[([a-z0-9-]+)\]$/i);
      if (mAttr) return this.hasAttribute(mAttr[1]);
      if (p === 'input:not([type="hidden"])') return this.tagName === 'INPUT' && this.type !== 'hidden';
      const mTagAttr = p.match(/^([a-z0-9]+)\[([a-z0-9-]+)\]$/i);
      if (mTagAttr) return this.tagName === mTagAttr[1].toUpperCase() && this.hasAttribute(mTagAttr[2]);
      return this.tagName === p.toUpperCase();
    });
  }
  querySelectorAll(sel) {
    const found = [];
    const walk = node => {
      for (const child of node.children) {
        if (child.matches(sel)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  compareDocumentPosition(other) {
    if (this === other) return 0;
    return this._order > other._order ? 2 : 4;
  }
  getClientRects() { return this.attrs['data-hidden'] ? [] : [{width: 10, height: 10}]; }
  click() { this.clicked += 1; }
  focus() { this.focused = true; }
  select() {}
  dispatchEvent() {}
}

const root = new Element('html', {}, [
  new Element('head', {}, [new Element('title', {}, ['Test'])]),
  new Element('body', {}, [
    new Element('button', {id: 'btn-continue'}, ['Continue']),
    new Element('h2', {id: 'hdr-billing'}, ['Billing']),
    new Element('label', {for: 'email-input'}, ['Email Address ', new Element('span', {}, ['*'])]),
    new Element('input', {id: 'email-input', type: 'email'}),
    new Element('label', {}, ['Display Name ', new Element('input', {id: 'wrap-input', type: 'text'})]),
    new Element('input', {id: 'aria-search', type: 'search', 'aria-label': 'Search query box'}),
    new Element('span', {id: 'lbl-ref'}, ['Project Title']),
    new Element('input', {id: 'labelledby-input', type: 'text', 'aria-labelledby': 'lbl-ref'}),
    new Element('div', {id: 'toast-wrap', class: 'toast'}, [
      new Element('p', {id: 'toast-msg'}, ['Preferences saved'])
    ]),
    new Element('input', {id: 'hidden-secret', type: 'hidden', value: 'x'}),
    new Element('input', {id: 'submit-save', type: 'submit', value: 'Save'}),
    new Element('div', {'aria-hidden': 'true'}, [
      new Element('button', {id: 'hidden-btn'}, ['Continue'])
    ]),
    new Element('ul', {id: 'nav-list'}, [
      new Element('li', {id: 'item-1'}, ['Alpha'])
    ]),
    new Element('script', {}, ['Preferences saved']),
  ])
]);

let seq = 0;
const assignOrder = node => {
  node._order = ++seq;
  for (const child of node.children) assignOrder(child);
};
assignOrder(root);

const body = root.children[1];
global.window = {};
global.getComputedStyle = () => ({visibility: 'visible', display: 'block'});
global.InputEvent = class InputEvent { constructor(t, o) { this.type = t; Object.assign(this, o); } };
global.Event = class Event { constructor(t, o) { this.type = t; Object.assign(this, o); } };
global.document = {
  nodeType: 9,
  documentElement: root,
  body,
  getElementById(id) {
    return root.querySelectorAll('*').find(el => el.id === id) || null;
  },
  querySelectorAll(sel) {
    if (sel === 'body *') return body.querySelectorAll('*');
    return root.querySelectorAll(sel);
  },
};

const actionFn = eval('(' + payload.action_script + ')');
const waitFn = eval('(' + payload.wait_script + ')');
const observeFn = eval('(' + payload.observe_script + ')');

const results = {};
for (const tc of payload.cases) {
  if (tc.mode === 'observe') {
    try { results[tc.name] = observeFn(tc.request); }
    catch (err) { results[tc.name] = {error: err.message}; }
  } else if (tc.mode === 'wait') {
    results[tc.name] = waitFn(tc.request);
  } else if (tc.mode === 'action') {
    results[tc.name] = actionFn(tc.request);
  }
}
results._clicked = {
  continue: document.getElementById('btn-continue').clicked,
  hiddenBtn: document.getElementById('hidden-btn').clicked,
};
process.stdout.write(JSON.stringify(results));
"""


class BrowserUseSelectorParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapter = _load_adapter()

    def test_js_selector_parity_with_playwright_for_role_label_and_text(self):
        if shutil.which("node") is None:
            self.skipTest("node is not installed")
        payload = {
            "action_script": self.adapter._ACTION_SCRIPT,
            "wait_script": self.adapter._WAIT_SCRIPT,
            "observe_script": self.adapter._OBSERVE_SCRIPT,
            "cases": [
                # Issue #57 row 1: case-insensitive role name matching (and skip aria-hidden).
                {
                    "name": "role_button_case_insensitive_count",
                    "mode": "observe",
                    "request": {
                        "selector": {"role": "button", "name": "CONTINUE"},
                        "kind": "count",
                    },
                },
                {
                    "name": "role_button_click",
                    "mode": "action",
                    "request": {
                        "op": "click",
                        "selector": {"role": "button", "name": "CONTINUE"},
                    },
                },
                {
                    "name": "role_button_wait",
                    "mode": "wait",
                    "request": {
                        "selector": {"role": "button", "name": "CONTINUE"},
                        "state": "visible",
                    },
                },
                # Issue #57 row 2: label substring + nested span, plus aria-label / aria-labelledby.
                {
                    "name": "label_substring_for_id",
                    "mode": "observe",
                    "request": {
                        "selector": {"label": "Email Address"},
                        "kind": "count",
                    },
                },
                {
                    "name": "label_wait",
                    "mode": "wait",
                    "request": {
                        "selector": {"label": "email address"},
                        "state": "visible",
                    },
                },
                {
                    "name": "label_wrapped_control",
                    "mode": "observe",
                    "request": {
                        "selector": {"label": "Display Name"},
                        "kind": "count",
                    },
                },
                {
                    "name": "label_aria_label",
                    "mode": "observe",
                    "request": {
                        "selector": {"label": "Search query"},
                        "kind": "count",
                    },
                },
                {
                    "name": "label_aria_labelledby",
                    "mode": "observe",
                    "request": {
                        "selector": {"label": "Project Title"},
                        "kind": "count",
                    },
                },
                # Issue #57 row 3: text= returns smallest matching element, not ancestor div+p.
                {
                    "name": "text_smallest_element_count",
                    "mode": "observe",
                    "request": {
                        "selector": {"text": "Preferences saved"},
                        "kind": "count",
                    },
                },
                {
                    "name": "text_submit_input",
                    "mode": "observe",
                    "request": {
                        "selector": {"text": "Save"},
                        "kind": "count",
                    },
                },
                # Issue #57 row 4: implicit HTML roles (heading, listitem) & exclude input[type=hidden].
                {
                    "name": "role_heading_h2",
                    "mode": "observe",
                    "request": {
                        "selector": {"role": "heading", "name": "Billing"},
                        "kind": "text",
                    },
                },
                {
                    "name": "role_listitem",
                    "mode": "observe",
                    "request": {
                        "selector": {"role": "listitem"},
                        "kind": "count",
                    },
                },
                {
                    "name": "role_textbox_excludes_hidden_input",
                    "mode": "observe",
                    "request": {
                        "selector": {"role": "textbox"},
                        "kind": "count",
                    },
                },
            ],
        }
        proc = subprocess.run(
            ["node", "-e", _NODE_DOM_HARNESS],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
        )
        out = json.loads(proc.stdout)

        self.assertEqual(out["role_button_case_insensitive_count"], {"value": 1})
        self.assertTrue(out["role_button_click"]["ok"])
        self.assertEqual(out["_clicked"], {"continue": 1, "hiddenBtn": 0})
        self.assertEqual(out["role_button_wait"], {"matched": True})

        self.assertEqual(out["label_substring_for_id"], {"value": 1})
        self.assertEqual(out["label_wait"], {"matched": True})
        self.assertEqual(out["label_wrapped_control"], {"value": 1})
        self.assertEqual(out["label_aria_label"], {"value": 1})
        self.assertEqual(out["label_aria_labelledby"], {"value": 1})

        self.assertEqual(out["text_smallest_element_count"], {"value": 1})
        self.assertEqual(out["text_submit_input"], {"value": 1})

        self.assertEqual(out["role_heading_h2"], {"value": "Billing"})
        self.assertEqual(out["role_listitem"], {"value": 1})
        # 3 visible textboxes (email-input, wrap-input, labelledby-input), NOT hidden-secret or searchbox.
        self.assertEqual(out["role_textbox_excludes_hidden_input"], {"value": 3})

    def test_cdp_query_ax_tree_resolves_role_with_playwright_name_matching(self):
        calls: list[tuple[str, dict]] = []
        released: list[str] = []

        class _AX:
            async def enable(self, params, session_id=None):
                calls.append(("Accessibility.enable", params))

            async def queryAXTree(self, params, session_id=None):
                calls.append(("Accessibility.queryAXTree", params))
                return {
                    "nodes": [
                        {
                            "ignored": True,
                            "backendDOMNodeId": 10,
                            "role": {"value": "heading"},
                            "name": {"value": "Billing hidden"},
                        },
                        {
                            "ignored": False,
                            "backendDOMNodeId": 11,
                            "role": {"value": "heading"},
                            "name": {"value": "Account Settings"},
                        },
                        {
                            "ignored": False,
                            "backendDOMNodeId": 12,
                            "role": {"value": "heading"},
                            "name": {"value": "Billing & Plans"},
                        },
                    ]
                }

        class _DOM:
            async def getDocument(self, params, session_id=None):
                calls.append(("DOM.getDocument", params))
                return {"root": {"backendNodeId": 1}}

            async def resolveNode(self, params, session_id=None):
                calls.append(("DOM.resolveNode", params))
                return {"object": {"objectId": f"obj-{params['backendNodeId']}"}}

        class _Runtime:
            async def evaluate(self, params, session_id=None):
                calls.append(("Runtime.evaluate", params))
                return {"result": {"type": "undefined"}}

            async def callFunctionOn(self, params, session_id=None):
                calls.append(("Runtime.callFunctionOn", params))
                return {"result": {"type": "undefined"}}

            async def releaseObject(self, params, session_id=None):
                released.append(params["objectId"])

        class _Client:
            class send:
                Accessibility = _AX()
                DOM = _DOM()
                Runtime = _Runtime()

        seen_payloads: list[dict] = []

        class _Page:
            _client = _Client()

            @property
            async def session_id(self):
                return "sess-1"

            async def evaluate(self, _script, payload):
                seen_payloads.append(payload)
                return json.dumps({"value": 1})

        result = asyncio.run(
            self.adapter._json_call(
                _Page(),
                self.adapter._OBSERVE_SCRIPT,
                {"selector": {"role": "heading", "name": "BILLING"}, "kind": "count"},
            )
        )
        self.assertEqual(result, {"value": 1})
        ax_queries = [p for name, p in calls if name == "Accessibility.queryAXTree"]
        self.assertEqual(ax_queries, [{"backendNodeId": 1, "role": "heading"}])
        # Only backendDOMNodeId 12 matched "BILLING" case-insensitively (10 ignored, 11 non-matching).
        resolved_ids = [
            p["backendNodeId"] for name, p in calls if name == "DOM.resolveNode"
        ]
        self.assertEqual(resolved_ids, [12])
        self.assertEqual(released, ["obj-12"])
        self.assertTrue(seen_payloads[0].get("_use_ax_nodes"))

    def test_cdp_query_ax_tree_failure_falls_back_to_js_selector(self):
        seen_payloads: list[dict] = []

        class _BrokenAX:
            async def enable(self, _params, session_id=None):
                raise RuntimeError("CDP AX unavailable")

        class _Client:
            class send:
                Accessibility = _BrokenAX()

        class _Page:
            _client = _Client()

            @property
            async def session_id(self):
                return "sess-1"

            async def evaluate(self, _script, payload):
                seen_payloads.append(payload)
                return json.dumps({"value": 2})

        result = asyncio.run(
            self.adapter._json_call(
                _Page(),
                self.adapter._OBSERVE_SCRIPT,
                {"selector": {"role": "button", "name": "Continue"}, "kind": "count"},
            )
        )
        self.assertEqual(result, {"value": 2})
        self.assertFalse(seen_payloads[0].get("_use_ax_nodes"))


if __name__ == "__main__":
    unittest.main()
