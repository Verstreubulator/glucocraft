# License: AGPL-3.0-only (LICENSE).
"""A language file that cannot be downloaded is tried again, and no card shows a text key while it is missing.

glucocraft-i18n.js runs here on its own, with a fetch that answers as each test says and with timers that run when the
test lets their time pass:

- a failed download (no connection, a server error, a file that is no JSON, English not found) is tried again after 5,
  15 and 30 seconds, then once a minute; one request per file and try, however many cards wait; logged once;
- load() ends only when the files are read, so ready() stays false and the cards wait instead of drawing keys;
- a language without a file (HTTP 404) uses the English texts at once.
"""

from __future__ import annotations

import json
import textwrap

from js_i18n import WWW, i18n_prelude
from node_runner import needs_node, node_json
from test_accessibility_checks import JS

SRC = (WWW / "glucocraft-i18n.js").as_uri()
# answers: file -> the answers of its requests in order (the last one stays): a status, "offline", "html" or the texts;
# pass(seconds): the timers due in that time run, in order
RIG = textwrap.dedent("""
    const answers = {}, asked = [], warned = [], timers = []; let clock = 0;
    globalThis.fetch = async (url) => {
      const id = String(url).split("/i18n/")[1], queue = answers[id] || [404];
      asked.push([clock, id]);
      const a = queue.length > 1 ? queue.shift() : queue[0];
      if (a === "offline") throw new TypeError("Failed to fetch");
      if (typeof a === "number") return { ok: false, status: a, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => { if (a === "html") throw new SyntaxError("<"); return a; } };
    };
    globalThis.setTimeout = (run, ms) => { timers.push([clock + ms / 1000, run]); };
    console.warn = (...a) => { warned.push(a.join(" ")); };
    const settle = async () => { for (let i = 0; i < 50; i++) await null; };
    const pass = async (seconds) => {
      const end = clock + seconds;
      for (;;) {
        await settle();
        timers.sort((a, b) => a[0] - b[0]);
        if (!timers.length || timers[0][0] > end) break;
        const [at, run] = timers.shift(); clock = at; run();
      }
      clock = end;
    };
""")


def _module(body: str) -> object:
    """Run body after the language module's import, with nothing loaded; i: the module."""
    return node_json(
        RIG
        + f"await import({json.dumps(SRC)});\nconst i = globalThis.glucocraftI18n;\n"
        + "const out = await (async () => {"
        + body
        + '})();\nprocess.stdout.write("\\u0001" + JSON.stringify(out));',
        prelude=False,
    )


@needs_node
def test_a_failed_language_file_is_tried_again_until_it_is_read():
    out = _module("""
        const en = { language: "en" };
        answers["en/frontend.json"] = [502, "offline", "html", 404, 500, 500, { a: "text" }];
        let drawn = 0;
        for (let card = 0; card < 20; card++) i.load(en).then(() => { drawn += 1; });
        const before = [];
        for (const s of [0, 5, 15, 30, 60, 60]) { await pass(s); before.push([drawn, i.ready(en), i.loaded()]); }
        await pass(60);
        const after = [drawn, i.ready(en), i.loaded(), i.t("a")];
        await i.load(en); await pass(3600);
        return { before, after, at: asked.map(([t]) => t), warned: warned.length };
    """)
    assert out["before"] == [[0, False, False]] * 6
    assert out["after"] == [20, True, True, "text"]
    assert out["at"] == [0, 5, 20, 50, 110, 170, 230]  # one request per try, none once it is read
    assert out["warned"] == 1


@needs_node
def test_a_language_without_a_file_uses_english_at_once_and_a_failed_one_waits():
    out = _module("""
        answers["en/frontend.json"] = [{ a: "text", b: "more" }];
        await i.load({ language: "nl-BE" }); await settle();
        const missing = [i.ready({ language: "nl-BE" }), i.t("a"), asked.length, warned.length];
        answers["pt/frontend.json"] = [503, { a: "texto" }];
        let done = false;
        i.load({ language: "pt" }).then(() => { done = true; });
        await pass(4); const waiting = [done, i.ready({ language: "pt" })];
        await pass(1); await settle();
        return { missing, waiting, then: [done, i.t("a"), i.t("b"), i.language] };
    """)
    assert out["missing"] == [True, "text", 3, 0]  # en, nl, nl-BE
    assert out["waiting"] == [False, False]
    assert out["then"] == [True, "texto", "more", "pt"]


@needs_node
def test_every_card_draws_its_texts_when_the_language_file_arrives():
    """A card on the page before the texts: nothing drawn, then the whole card, without a new state."""
    states = {"sensor.glucocraft_configuration": {"state": "ok", "attributes": {"unit": "mg/dL"}}}
    texts = json.dumps({"ui.x": "x"})
    out = node_json(
        RIG
        + i18n_prelude(areas=()).replace("import.meta.url", json.dumps(SRC))
        + textwrap.dedent("""
            globalThis.window = globalThis; globalThis.location = { pathname: "/" }; const reg = {};
            globalThis.HTMLElement = class { attachShadow() { this.shadowRoot = { innerHTML: "",
              querySelector: () => null, querySelectorAll: () => [] }; return this.shadowRoot; } };
            globalThis.customElements = { get: (n) => reg[n], define: (n, c) => { reg[n] = c; } };
        """)
        + f"""answers["en/frontend.json"] = [502, 502, {texts}];
        const hass = {{ language: "en", states: {json.dumps(states)} }}, cards = [];
        """
        + JS["ui"].replace("import.meta.url", json.dumps(SRC))
        + """
        class Probe extends GCBase { draw() { this.drawn = (this.drawn || 0) + 1; this.text = gcT("ui.x"); } }
        for (let n = 0; n < 5; n++) { const c = new Probe(); c.setConfig({}); c.hass = hass; c.hass = hass; cards.push(c); }
        await pass(19); const before = cards.map((c) => c.drawn || 0);
        await pass(1); await settle();
        process.stdout.write("\\u0001" + JSON.stringify([before, cards.map((c) => [c.drawn, c.text])]));
        """,
        prelude=False,
    )
    assert out == [[0] * 5, [[1, "x"]] * 5]
