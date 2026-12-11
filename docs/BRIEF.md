# Project 2 — Video Incident Intelligence

**This is the pre-build brief** (header added 10 Dec 2026). It was written on
26 Jul 2026, before the build, and is kept as the design record. It does not
describe the app as it is: the [README](../README.md) does. The app shipped on
1 Aug 2026. Where a decision changed during the build, the revision is noted
inline. Plans that were never built are marked *Not built*.

---

## The problem

A warehouse has cameras. Nobody watches them.

Footage is reviewed after something goes wrong, by scrubbing hours of video
looking for the moment. Meanwhile the things a supervisor actually wants to know
— *was the fire exit blocked this week? how long was the dock congested? did
anyone work at height without a harness?* — are answerable from that footage and
nobody has the time.

That's the gap. Not object detection for its own sake: **search and summary over
footage, in plain language.**

## What it should do

| | |
|---|---|
| **Ask in plain language** | "Show me every time the loading bay was blocked last week." "Was anyone in Zone C without a hi-vis vest?" *Revised: a question runs over one video at a time, not across days of footage.* |
| **Summarise a shift** | Ten hours in, five moments out — with timestamps and a thumbnail each. *Not built: there is no summary feature.* |
| **Open incidents automatically** | A check that trips with enough confidence files an incident with the frame attached. *Revised: incidents leave through CSV, JSON or a generic webhook — see open question 4.* |
| **Stay auditable** | Every answer cites the clip and timestamp it came from. The model writes the sentence; the evidence is real. *Revised: the answer cites timestamps in its text. The frames shown with it are every frame retrieved for the question, not only the ones it cites.* |

## Where this sits

Second in a series that adds one input modality at a time — text, then video,
then voice. The series shares an approach, not a codebase.

*Revised 1 Aug 2026:* the original plan had this writing into the previous
project's database, reusing its planner and guardrail layer. None of that
survived contact with the build. This runs standalone, shares no code, and
exports through formats anything can read. Independence turned out to be worth
more than reuse — it can be evaluated, cloned and run without knowing another
project exists.

---

## Constraints

- **₹0.** No GPU, no managed services, nothing with a monthly bill.
- **Runs on a laptop.** Two commands.
- **Apache 2.0**, and honest about limits in the README.

## Technical approach — first pass

The naive approach (send every frame to a vision model) is both too slow and too
expensive even on free tiers. The design problem is **what to send**.

```
video file
   │
   ├─ 1. Sample frames        ffmpeg, ~1 fps, plus scene-change detection
   │                          so static periods cost nothing
   │                          (Revised: OpenCV decodes, no ffmpeg; there is
   │                          no scene-change detection, step 2 does that job)
   │
   ├─ 2. Filter               cheap local motion/diff pass — skip frames where
   │                          nothing changed. This is where the cost saving is.
   │
   ├─ 3. Describe             free vision model (Gemini free tier / local
   │                          Moondream or Qwen-VL) → text description per
   │                          surviving frame, with timestamp
   │
   ├─ 4. Index               embed descriptions → ChromaDB, timestamp as metadata
   │                          (Revised: no ChromaDB, see the table below)
   │
   └─ 5. Answer              plain-language query → vector search over
                             descriptions → LLM composes the answer, citing
                             timestamps → optional incident write-back
                             (Revised: no write-back; a question writes
                             nothing, incidents come only from checks)
```

**The interesting engineering is step 2.** Getting from "30 fps × 10 hours" to
"a few hundred frames worth describing" without missing the event is the whole
problem. *Measured after the build across four synthetic sample clips (30 fps):
sampling at 1 fps dropped 96.5% of frames (50 of 1,446 kept), and the motion
filter at its default threshold dropped a further 66% of those (17 of 50 sent),
with a spread of 10% to 88% depending on how static the footage is. See the
README for the table; `scripts/measure_filter.py` re-runs it on the pinned clips
and saves `docs/filter-results.txt`.*

### Candidate free components

| Need | Option | Notes |
|---|---|---|
| Frame extraction | `ffmpeg` | Already available; scene-change filter is built in. *Revised: OpenCV, which bundles its own decoders; no ffmpeg needed* |
| Motion filtering | OpenCV frame differencing | Local, fast, free |
| Vision model | Gemini free tier | Generous free quota, no card |
| Vision model (offline) | Moondream 2 / Qwen2-VL 2B via Ollama | Runs on CPU/M-series, slower |
| Embeddings | sentence-transformers | *Revised: Gemini embeddings API — no torch, smaller install* |
| Vector store | ChromaDB | *Revised: dropped. A few hundred frames is a numpy cosine scan, not a database* |
| Sample footage | Public warehouse/CCTV datasets, or record a phone video of a desk setup | **Must not use real footage of identifiable people** |

---

## Open questions — resolved 31 Jul 2026

1. **Sample data.** ✅ **NVIDIA PhysicalAI SDG-Warehouse** synthetic dataset
   (`nvidia/PhysicalAI-WorldModel-Synthetic-Warehouse-Operations-Scenes` on
   Hugging Face). Fully rendered in Isaac Sim — no real footage, no real
   people, zero privacy exposure (stronger than "faces blurred": there are no
   faces to blur). Licensed **OpenMDW 1.1** (Linux Foundation, permissive,
   redistribution allowed with attribution). Four scenarios, three of them
   literally safety incidents: forklift–human near-miss, warehouse fire +
   evacuation, forklift–shelf collision, routine box-pickup (our negative/
   baseline case). Same provenance pattern as project 1 (NVIDIA source,
   stated once in README + NOTICE, never the headline) — precedent already
   set, no new positioning problem.
   - **Practical note:** shards are ~5 GB each — far too big to ship. Plan:
     download one shard per scenario, `ffmpeg`-trim to a 30–90s highlight
     clip, keep only the trimmed MP4s (a few MB total) in `data/sample/`,
     discard the shard. Attribution goes in NOTICE, same as project 1.
     *Not built:* no video is committed, and nothing is trimmed.
     `scripts/fetch_sample.py` streams each pinned shard only as far as its
     first clip and saves that clip untrimmed.
2. **Vision model choice.** ✅ Mirror project 1's dual-path pattern: **Gemini
   free tier** primary (fast to build against), **local Moondream 2 via
   Ollama** as the offline fallback (`VISION_PROVIDER=ollama`). That option
   exists in the code but has not been tested end to end in this repo, so
   "runs entirely offline" is not yet a claim the repo can make.
3. **How much do we describe?** ✅ **Targeted checks**, not dense captions —
   a fixed condition list evaluated per surviving frame (exit blocked /
   clear, hi-vis vest present, forklift proximity to a person, congestion).
   Cheaper, more auditable, and maps directly onto the four SDG-Warehouse
   scenarios. Dense captioning stays an explicit non-goal for v1.
   *Revised 1 Aug 2026:* the list is not fixed. Users write the checks, and
   the built-in profiles are starting points. The model does also write a
   one-sentence description of each frame sent, which is what questions search.
4. **Standalone or extension?** ✅ **Standalone repo.**
   *Revised 1 Aug 2026:* the original plan was to write directly into project
   1's SQLite safety-incident table. That was dropped — it made this project a
   plugin of another one, and coupled it to a schema it does not own. Incidents
   now leave through CSV, JSON or a **generic webhook** that points anywhere.
   Any consumer, including project 1, is free to read them; nothing here knows
   or cares which. The projects share ideas and discipline, not runtime.

## Scope discipline

The previous build took far longer than planned because the scope kept growing.
For this one:

**In scope for v1**
- One video file at a time, uploaded through a UI
- Plain-language search over it, with timestamped results
- Shift summary. *Not built:* there is no summary feature.
- Sample footage that ships with the repo. *Not built:* the clips are
  downloaded by `scripts/fetch_sample.py` and are not committed.

**Explicitly not in v1**
- Live RTSP streams
- Multi-camera correlation
- Person tracking or re-identification
- Anything requiring a GPU

---

## Lessons carried into this build

Written down because they cost real time:

1. **Record the demo early.** Two serious bugs were found only by recording a
   walkthrough — a read query that wrote to the database, and an agent that
   couldn't reach its own tools. Recording forces the paths a user takes.
2. **Never let a question mutate state.** Separate read intents from write
   intents explicitly, and test it.
3. **Substring matching in routers is a trap.** Whole-word, weighted, scored.
4. **Check the read path, not just the write path.** The document pipeline
   worked perfectly for days while the UI showed nothing, because status was
   read from one store and written to another.
5. **A demo that reports false success is worse than one that fails.** A
   document with no extractable text was scored 4.2/5 and auto-approved.
6. **Ship the honest limitations in the README.** It takes a paragraph, and
   it's the thing people actually respect.
