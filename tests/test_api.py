# SPDX-License-Identifier: Apache-2.0
"""Offline API checks — no network, no API key needed.

Run: python tests/test_api.py

The two pieces of real logic have their own self-checks:
    python -m backend.pipeline     decode, motion filter, frame cap
    python -m backend.analysis     trip rules, incident merging, cosine search
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Point at a scratch database so a test run never touches real data.
_tmp = tempfile.mkdtemp()
os.environ["DATA_DIR"] = _tmp
os.environ["DB_PATH"] = str(Path(_tmp) / "test.db")
# The first-run demo would add a video these assertions do not expect, and
# would send frames to the vision model on every test run when a key is set.
os.environ["SEED_DEMO"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import app  # noqa: E402


def main() -> None:
    with TestClient(app) as c:
        # Schema must exist by the time the first request lands. This is the
        # regression that broke when startup moved to a lifespan handler.
        r = c.get("/api/health")
        assert r.status_code == 200, r.text
        assert r.json()["provider"] in ("gemini", "ollama")

        # A template placeholder must never be treated as a real key. run.sh
        # copies .env.example to .env, and load_dotenv does not override, so an
        # untouched placeholder would otherwise shadow a real key permanently
        # and the app would report "API key not valid" instead of "not set".
        from backend.config import _first_real
        import os as _os
        _os.environ["__T_PLACEHOLDER"] = "your-key-here"
        _os.environ["__T_REAL"] = "AQ.realkeyvalue"
        assert _first_real("__T_PLACEHOLDER", "__T_REAL") == "AQ.realkeyvalue", \
            "a placeholder must fall through to the next candidate"
        assert _first_real("__T_PLACEHOLDER") == ""
        assert _first_real("__T_MISSING_ENTIRELY") == ""

        profiles = c.get("/api/profiles").json()
        assert len(profiles) >= 4, f"built-in profiles missing: {profiles}"
        assert any(p["profile"] == "Safety compliance" for p in profiles)

        # --- Videos -----------------------------------------------------
        v = c.post("/api/videos/sample").json()
        assert v["duration_s"] > 0 and v["status"] == "uploaded"
        assert "stored_path" not in v, "host filesystem paths must not leak over HTTP"

        listed = c.get("/api/videos").json()
        assert len(listed) == 1 and "stored_path" not in listed[0]

        assert c.get(f"/api/videos/{v['id']}/stream").status_code == 200
        assert c.get("/api/videos/9999").status_code == 404

        # Upload guards
        assert c.post("/api/videos", files={"file": ("x.txt", b"nope", "text/plain")}).status_code == 400

        # Thumbnails must stay inside their root, whatever the path says.
        from backend import config
        root = Path(config.THUMB_DIR).resolve()
        assert not (root / "../../../etc/passwd").resolve().is_relative_to(root)
        assert c.get("/api/thumbs/nope/missing.jpg").status_code == 404
        # A real file just outside the root, asked for with an encoded "../"
        # (a literal one is collapsed by the client before it is sent).
        (Path(config.DATA_DIR) / "outside.jpg").write_bytes(b"not a thumbnail")
        assert c.get("/api/thumbs/..%2Foutside.jpg").status_code == 404

        # --- Checks: the part users build -------------------------------
        made = c.post("/api/checks", json={
            "profile": "Custom", "question": "How many forklifts are visible?",
            "kind": "count", "severity": "high", "trips_when": ">2",
        })
        assert made.status_code == 200, made.text
        cid = made.json()["id"]
        assert made.json()["builtin"] == 0

        upd = c.put(f"/api/checks/{cid}", json={
            "profile": "Custom", "question": "How many pallets are visible?",
            "kind": "count", "severity": "low", "trips_when": ">5", "active": False,
        })
        assert upd.json()["question"].startswith("How many pallets")
        assert upd.json()["active"] == 0

        # A profile with nothing active cannot be analysed — better a clear
        # 400 than a run that quietly describes frames against no questions.
        # This must hold whether or not an API key is configured: request
        # validation runs before the environment check, so a clean clone with
        # no .env still gets the specific error rather than a generic 503.
        assert c.post(f"/api/videos/{v['id']}/analyze", json={"profile": "Custom"}).status_code == 400
        assert c.post(f"/api/videos/{v['id']}/analyze", json={"profile": "Nope"}).status_code == 400
        # Mode is constrained by the schema.
        assert c.post(f"/api/videos/{v['id']}/analyze",
                      json={"profile": "Safety compliance", "mode": "banana"}).status_code == 422

        assert c.delete(f"/api/checks/{cid}").status_code == 200
        assert c.delete(f"/api/checks/{cid}").status_code == 404

        # --- Incidents and stats ----------------------------------------
        assert c.get("/api/incidents").json() == []
        csv = c.get("/api/incidents/export.csv")
        assert csv.status_code == 200 and "timestamp" in csv.text
        # Sending is off until a webhook is configured, and nothing in this
        # project may depend on any other project being installed.
        assert c.post("/api/incidents/send").status_code == 400
        assert c.get("/api/incidents/export.json").json() == []

        s = c.get("/api/stats").json()
        assert s["videos"] == 1 and s["incidents_total"] == 0
        assert s["frames_skipped_pct"] == 0, "no completed runs yet"

        # Re-analysing must replace the previous result, not stack on it.
        # (The delete runs inside run_analysis; assert the statement is there
        # rather than sending frames to a model to prove it end to end.)
        import inspect

        from backend import analysis as _an
        src = inspect.getsource(_an.run_analysis)
        assert "DELETE FROM frames WHERE video_id=? AND run_id<>?" in src, \
            "a re-run must clear the previous run's frames"
        assert "DELETE FROM incidents WHERE video_id=?" in src, \
            "a re-run must clear the previous run's incidents"

        # --- Deletion is thorough ---------------------------------------
        assert c.delete(f"/api/videos/{v['id']}").status_code == 200
        assert c.get("/api/videos").json() == []
        assert c.delete(f"/api/videos/{v['id']}").status_code == 404

    print("ok — API surface, upload guards, path confinement and check CRUD all behave")


def keys_go_only_to_gemini() -> None:
    """The Gemini key must reach Gemini and nothing else, on every path that
    makes a request: analysing frames, Ask, and embeddings."""
    import asyncio

    import httpx

    from backend import config, vision

    seen: list[tuple[str, str | None]] = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.host, req.headers.get("x-goog-api-key")))
        if "generativelanguage" in req.url.host:
            body = {"candidates": [{"content": {"parts": [{"text": "[]"}]}}], "embeddings": []}
        else:
            body = {"response": "{}"}
        return httpx.Response(200, json=body)

    # Swap only the transport, so the app's own client and headers are under test.
    class Mocked(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(answer), **kw)

    saved = config.VISION_PROVIDER, config.GEMINI_API_KEY, httpx.AsyncClient
    httpx.AsyncClient = Mocked
    config.GEMINI_API_KEY = "test-key-not-real"
    frame = [(0.0, b"\xff\xd8\xff\xd9")]
    try:
        config.VISION_PROVIDER = "ollama"
        asyncio.run(vision.analyse_frames(frame, []))
        asyncio.run(vision.compose("q"))
        asyncio.run(vision.embed(["t"]))
        assert len(seen) == 2 and all(key is None for _, key in seen), f"the Gemini key went to Ollama: {seen}"

        seen.clear()
        config.VISION_PROVIDER = "gemini"
        asyncio.run(vision.analyse_frames(frame, []))
        asyncio.run(vision.compose("q"))
        asyncio.run(vision.embed(["t"]))
        assert len(seen) == 3 and all(host == "generativelanguage.googleapis.com" and key == "test-key-not-real"
                                      for host, key in seen), seen
    finally:
        config.VISION_PROVIDER, config.GEMINI_API_KEY, httpx.AsyncClient = saved
    print("ok — the Gemini key goes to Gemini only, never to the Ollama server")


def demo_seeds_once() -> None:
    """The demo sends frames on a new install's first start, and never again:
    not on a restart after every video is deleted."""
    from backend import app as app_module, config

    calls: list[int] = []

    async def fake_seed() -> None:
        pass

    def count() -> object:
        calls.append(1)
        return fake_seed()

    saved = config.SEED_DEMO, config.VISION_PROVIDER, config.GEMINI_API_KEY, app_module._seed_demo
    config.SEED_DEMO, config.VISION_PROVIDER, config.GEMINI_API_KEY = True, "gemini", "test-key-not-real"
    app_module._seed_demo = count
    db = app_module.db
    try:
        db.init()
        assert not db.one("SELECT 1 AS x FROM videos LIMIT 1"), "this check needs an empty library"

        # An install that has held a video (main() added and deleted one), with
        # no marker yet, as after upgrading: marked, never seeded.
        if not db.one("SELECT 1 AS x FROM sqlite_sequence WHERE name='videos'"):
            db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('videos', 1)")
        app_module.DEMO_MARKER.unlink(missing_ok=True)
        with TestClient(app):
            pass
        assert calls == [] and app_module.DEMO_MARKER.exists(), "an install that has held a video must not seed"

        # A new install: seeds once, then a restart with no videos sends nothing.
        db.execute("DELETE FROM sqlite_sequence WHERE name='videos'")
        app_module.DEMO_MARKER.unlink()
        with TestClient(app):
            pass
        assert calls == [1], f"a new install must seed the demo once, got {len(calls)}"
        assert app_module.DEMO_MARKER.exists()

        with TestClient(app):                     # restart: no videos, marker present
            pass
        assert calls == [1], "a restart with no videos must not seed, or send, again"
    finally:
        config.SEED_DEMO, config.VISION_PROVIDER, config.GEMINI_API_KEY, app_module._seed_demo = saved
    print("ok — the demo seeds once, and a restart with no videos sends nothing")


def vision_requests_counted() -> None:
    """The dashboard's vision-request count must match the requests made: one
    per batch on Gemini, one per frame on Ollama, including a partial last
    batch, and the no-filter baseline must use each run's own request size."""
    import asyncio
    import logging
    import math
    import sqlite3

    import httpx

    from backend import app as app_module, config, db

    seen: list[str] = []
    fail_at = {"n": 0}                  # Ollama answers 500 to this request number

    def answer(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        seen.append(path)
        if path.endswith("/api/generate") and seen.count(path) == fail_at["n"]:
            return httpx.Response(500)
        if path.endswith(":generateContent"):
            text = '[{"frame": 0, "description": "a test frame", "answers": []}]'
            body = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            return httpx.Response(200, json=body)
        if path.endswith(":batchEmbedContents"):
            return httpx.Response(200, json={"embeddings": [{"values": [0.0] * 768}]})
        reply = '{"description": "a test frame", "answers": []}'
        return httpx.Response(200, json={"response": reply})

    class Mocked(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(answer), **kw)

    saved = (config.VISION_PROVIDER, config.GEMINI_API_KEY, config.FRAMES_PER_CALL,
             httpx.AsyncClient)
    httpx.AsyncClient = Mocked
    config.GEMINI_API_KEY = "test-key-not-real"
    config.FRAMES_PER_CALL = 3          # several batches, the last one partial
    db.init()
    db.execute("DELETE FROM videos")    # the baseline sums every completed run
    expected = {"gemini": 3, "ollama": 1}
    baseline = requests = 0
    try:
        for provider in ("gemini", "ollama"):   # no delete between: the runs mix
            config.VISION_PROVIDER = provider
            seen.clear()
            asyncio.run(app_module._seed_demo())
            run = db.one("SELECT status, frames_sampled, frames_kept, api_calls, "
                         "frames_per_request FROM runs ORDER BY id DESC LIMIT 1")
            assert run and run["status"] == "done", run
            vision = [p for p in seen if p.endswith((":generateContent", "/api/generate"))]
            assert run["frames_kept"] > expected[provider] and vision, (provider, run, seen)
            assert run["api_calls"] == len(vision), (provider, run["api_calls"], seen)
            assert run["api_calls"] == math.ceil(run["frames_kept"] / expected[provider]), run
            assert run["frames_per_request"] == expected[provider], run
            assert app_module.health()["frames_per_call"] == expected[provider]
            baseline += math.ceil(run["frames_sampled"] / expected[provider])
            requests += len(vision)
        stats = app_module.stats()
        assert stats["api_calls"] == requests, (stats["api_calls"], requests)
        assert stats["baseline_api_calls"] == baseline, (stats["baseline_api_calls"], baseline)

        # A run that fails counts each request that returned, not the one it
        # failed on.
        seen.clear()
        fail_at["n"] = 3
        quiet = logging.getLogger("backend.analysis")
        quiet.disabled = True             # the failure is expected; keep the output clean
        try:
            asyncio.run(app_module._seed_demo())
        finally:
            quiet.disabled = False
        run = db.one("SELECT status, api_calls FROM runs ORDER BY id DESC LIMIT 1")
        assert run["status"] == "failed" and run["api_calls"] == 2, run

        # A database made before frames_per_request: init adds the column once,
        # and its runs, counted per FRAMES_PER_CALL batch, keep that baseline.
        # DROP COLUMN needs SQLite 3.35 or newer.
        if sqlite3.sqlite_version_info >= (3, 35):
            db.execute("DELETE FROM videos")
            db.execute("ALTER TABLE runs DROP COLUMN frames_per_request")
            vid = db.execute("INSERT INTO videos (filename, stored_path) "
                             "VALUES ('old.mp4', 'old.mp4')")
            db.execute("INSERT INTO runs (video_id, profile, status, frames_sampled) "
                       "VALUES (?, 'x', 'done', 30)", (vid,))
            config.FRAMES_PER_CALL = 12
            db.init()
            db.init()
            cols = [c["name"] for c in db.query("PRAGMA table_info(runs)")]
            assert cols.count("frames_per_request") == 1, cols
            assert app_module.stats()["baseline_api_calls"] == 3, app_module.stats()
    finally:
        db.execute("DELETE FROM videos")
        (config.VISION_PROVIDER, config.GEMINI_API_KEY, config.FRAMES_PER_CALL,
         httpx.AsyncClient) = saved
    print("ok — the vision-request count matches the requests made, on Gemini and on Ollama")


def yes_no_reads_against_label() -> None:
    """Review's frame detail shows a yes/no answer beside the check's short name, so it must read against
    that name: a missing vest beside "Worker without a hi-vis vest" reads "yes", not the raw "false"."""
    from backend import analysis, db

    with TestClient(app) as c:
        vid = db.execute("INSERT INTO videos (filename, stored_path) VALUES ('t.mp4', 't.mp4')")
        rid = db.execute("INSERT INTO runs (video_id, profile, status) VALUES (?, 'Safety compliance', 'done')", (vid,))
        fid = db.execute("INSERT INTO frames (video_id, run_id, ts_s) VALUES (?, ?, 0)", (vid, rid))
        answers = {"Worker without a hi-vis vest": "false", "Person near a moving forklift": "true",
                   "Trip hazard on the floor": "false", "Walkway or fire exit blocked": "n/a"}
        for label, raw in answers.items():
            chk = db.one("SELECT id, kind, trips_when FROM checks WHERE label=? AND builtin=1", (label,))
            db.execute("INSERT INTO observations (video_id, run_id, frame_id, check_id, ts_s, value, tripped) "
                       "VALUES (?, ?, ?, ?, 0, ?, ?)",
                       (vid, rid, fid, chk["id"], raw, int(analysis.trips(chk["kind"], chk["trips_when"], raw))))
        # Odd wording on a check that trips on "false" still files it, and must still read "yes".
        odd = db.execute("INSERT INTO frames (video_id, run_id, ts_s) VALUES (?, ?, 1)", (vid, rid))
        vest = db.one("SELECT id, kind, trips_when FROM checks WHERE label=? AND builtin=1",
                      ("Worker without a hi-vis vest",))
        db.execute("INSERT INTO observations (video_id, run_id, frame_id, check_id, ts_s, value, tripped) "
                   "VALUES (?, ?, ?, ?, 1, 'No.', ?)",
                   (vid, rid, odd, vest["id"], int(analysis.trips(vest["kind"], vest["trips_when"], "No."))))

        def shown() -> list[dict]:
            return [{o["label"]: (o["reads"], o["tripped"]) for o in f["observations"]}
                    for f in c.get(f"/api/videos/{vid}/timeline").json()["frames"]]

        first, second = shown()
        assert first == {"Worker without a hi-vis vest": ("yes", 1), "Person near a moving forklift": ("yes", 1),
                         "Trip hazard on the floor": ("no", 0), "Walkway or fire exit blocked": ("n/a", 0)}, first
        assert second == {"Worker without a hi-vis vest": ("yes", 1)}, second
        # A rule edited after the run does not turn a row that tripped into "no".
        db.execute("UPDATE checks SET trips_when='' WHERE id=?", (vest["id"],))
        try:
            first, second = shown()
            assert first["Worker without a hi-vis vest"] == ("yes", 1) and second == {"Worker without a hi-vis vest": ("yes", 1)}
        finally:
            db.execute("UPDATE checks SET trips_when=? WHERE id=?", (vest["trips_when"], vest["id"]))
        db.execute("DELETE FROM videos WHERE id=?", (vid,))
    print("ok — yes/no answers read against the label shown beside them")


def rule_edit_keeps_older_readings() -> None:
    """A run stores each check's trips_when on its observations, so editing a check afterwards cannot turn
    an older frame's yes/no round. A worn vest under "flag when false" reads "Worker without a hi-vis
    vest: no", and keeps reading "no" after the rule is changed; a run made after the edit uses the new
    rule, and a stored blank rule stays blank. Observations from databases made before the column existed, or
    that cannot gain it, fall back to the check's rule."""
    import asyncio
    import sqlite3

    import httpx

    from backend import app as app_module, config, db

    db.init()
    vest = db.one("SELECT * FROM checks WHERE label=? AND builtin=1", ("Worker without a hi-vis vest",))
    assert vest["trips_when"] == "false", vest

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith(":batchEmbedContents"):
            return httpx.Response(200, json={"embeddings": [{"values": [0.0] * 768}]})
        text = ('[{"frame": 0, "description": "a worker in a vest", '
                '"answers": [{"id": %d, "value": "true", "confidence": 0.9}]}]' % vest["id"])
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    class Mocked(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(answer), **kw)

    saved = (config.VISION_PROVIDER, config.GEMINI_API_KEY, httpx.AsyncClient)
    httpx.AsyncClient, config.VISION_PROVIDER, config.GEMINI_API_KEY = Mocked, "gemini", "test-key-not-real"
    body = dict(vest, active=bool(vest["active"]), options=json.loads(vest["options"]) if vest["options"] else None)
    with TestClient(app) as c:
        def vest_rows(video_id: int) -> set:
            return {(o["reads"], o["tripped"]) for f in c.get(f"/api/videos/{video_id}/timeline").json()["frames"]
                    for o in f["observations"] if o["check_id"] == vest["id"]}

        def edit(rule: str) -> None:
            assert c.put(f"/api/checks/{vest['id']}", json=dict(body, trips_when=rule)).status_code == 200

        def run() -> int:
            asyncio.run(app_module._seed_demo())
            return db.one("SELECT video_id FROM runs WHERE status='done' ORDER BY id DESC LIMIT 1")["video_id"]

        try:
            db.execute("DELETE FROM videos")
            before = run()
            assert vest_rows(before) == {("no", 0)}, vest_rows(before)

            edit("true")
            assert vest_rows(before) == {("no", 0)}, ("an edit after the run turned old frames round",
                                                      vest_rows(before))
            after = run()
            assert after != before and vest_rows(after) == {("yes", 1)}, vest_rows(after)

            # A run made with a blank rule keeps it: blank never flags, and is not "no rule stored".
            edit("")
            blank = run()
            edit("false")
            assert vest_rows(blank) == {("yes", 0)}, ("a stored blank rule was replaced", vest_rows(blank))
            assert vest_rows(before) == {("no", 0)} and vest_rows(after) == {("yes", 1)}

            # A database made before observations.trips_when. Until init adds the column (and for good, if the
            # file is read-only), the timeline still works and old rows read with the check's current rule,
            # here "false", so a worn vest reads "no". init adds the column once; old rows keep that reading.
            # DROP COLUMN needs SQLite 3.35 or newer.
            if sqlite3.sqlite_version_info >= (3, 35):
                db.execute("ALTER TABLE observations DROP COLUMN trips_when")
                assert vest_rows(before) == {("no", 0)}, ("old rows must read with the check's rule",
                                                          vest_rows(before))
                db.init()
                db.init()
                cols = [r["name"] for r in db.query("PRAGMA table_info(observations)")]
                assert cols.count("trips_when") == 1, cols
                assert vest_rows(before) == {("no", 0)}, vest_rows(before)
            else:
                print("skipped: the migration part needs SQLite 3.35 or newer for DROP COLUMN")
        finally:
            db.execute("UPDATE checks SET trips_when=? WHERE id=?", (vest["trips_when"], vest["id"]))
            db.execute("DELETE FROM videos")
            config.VISION_PROVIDER, config.GEMINI_API_KEY, httpx.AsyncClient = saved
    print("ok — a check edited after a run leaves that run's yes/no readings as they were")


if __name__ == "__main__":
    main()
    demo_seeds_once()
    keys_go_only_to_gemini()
    vision_requests_counted()
    yes_no_reads_against_label()
    rule_edit_keeps_older_readings()
