# Video Incident Intelligence

**Ask a video your own questions in plain language and get timestamped answers, each with the frame it came from. Runs on a laptop with a Gemini API key.**

![Walkthrough: the landing page, the check answers for one cited frame, then writing a check](docs/demo.gif)

*Recorded on 13 Dec 2026 from the current app: one analysis run on a synthetic sample clip, the near-miss
clip that `scripts/fetch_sample.py` fetches. The frame detail is cropped from the Review page, which also
shows counts from this one run. Also as [MP4](docs/demo.mp4).*

You write the checks. A check is a question plus the kind of answer it expects:
yes/no, a count, one of a list, or free text. *Is the fire exit blocked? How
many pallets are on the floor? Is anyone working without a hi-vis vest?* The four
built-in check sets are examples. Nothing is trained for them; the questions
are the whole configuration.

## Run it

```bash
git clone https://github.com/Harshsoni-anlt/video-incident-intel
cd video-incident-intel
cp .env.example .env        # add a Gemini API key (free tier, no card when I set this up): https://aistudio.google.com/apikey
./run.sh
```

`run.sh` creates the virtualenv, installs the Python and UI dependencies on the
first run, then starts the API on port 8000 and the UI on port 5173. It is a
bash script, run so far only on macOS, and needs Python 3.11 or newer and
Node.js 20 or 22+ (the range the UI lockfile declares; so far run only on
Node 26). No ffmpeg install is needed, because OpenCV ships its own video
decoders.

Put the key in `.env` before running. If you add it later, stop `run.sh` and
start it again.

Then open <http://localhost:5173> and press **Open the app**. The first start
with Gemini or Ollama set up analyses one clip in the background, once, and the
dashboard fills in with its frame counts when that finishes. Until you fetch sample footage that
clip is a generated 30-second test pattern, and the Footage page says so.
Upload your own video under **Footage** and write your own questions under
**Checks**.

The code can also use a local Ollama model in place of the hosted one
(`VISION_PROVIDER=ollama`). That path sends one frame per request and searches
by keyword. It has no test against a real Ollama server and no recorded run
in this repo yet.

## Measured limits

- **It reads one frame per second by default.** An event shorter than about a
  second can fall between two frames.
- **The saving depends on the footage.** A local motion filter drops frames
  where nothing changed before anything is sent. Every count here is at the
  default motion threshold, 0.02 (`MOTION_THRESHOLD`). On the 30-second test pattern
  the app analyses on first start when no clip is downloaded, it sends 8 of 30 sampled frames
  (`python scripts/measure_filter.py` prints it). The 20-second self-check
  clip sends 8 of 20 (`python -m backend.pipeline`). Neither command needs a
  key. Run them with the virtualenv that `run.sh` creates
  (`source .venv/bin/activate`). The table for four downloaded clips is
  [further down](#measured-on-four-sample-clips).
- **The test set is small and synthetic.** Every clip measured in this repo is
  synthetic and 30 seconds or shorter. Nothing here measures how often the
  answers are right. One analysis run sends at most 400 frames to the model, the
  400 with the most motion, so a long quiet stretch can be left out.

One camera, one user, no live streams. The rest is under
[Honest limitations](#honest-limitations).

## Why this is not just "send the video to a vision model"

Ten hours of CCTV at 30 fps is 1,080,000 frames. Sending them all at 12 frames
a request would take 90,000 requests.

So the work is deciding **what to send**. The figures in this diagram are
arithmetic for that hypothetical ten-hour, 30 fps video at the default
settings. They are not a measured run:

```
video, ten hours at 30 fps      1,080,000 frames
  ──▶ sample at 1 fps           36,000 frames
  ──▶ motion filter             depends on the footage (not computed here)
  ──▶ cap (MAX_FRAMES = 400)    at most 400 frames, the ones with the most motion
  ──▶ batch 12 per request      at most 34 requests to the vision model, before retries
```

The 400 is a hard cap, not something the filter produces. Whatever passes the
filter beyond 400 frames is cut to the 400 with the most motion.

- **Sampling** at 1 fps drops 97% of a 30 fps video's frames before anything looks at them.
- **The motion filter** compares each frame against the last one *kept* — not
  the last one seen, so a slow drift still accumulates past the threshold — and
  discards a frame whose mean change on a 64×64 greyscale copy is below the
  threshold (0.02 by default). It runs locally and makes no API calls.
- **Batching** packs 12 frames into a single request, so one analysis run makes
  at most 34 vision requests to Gemini, before retries.
- **Low media resolution** (`MEDIA_RESOLUTION`) makes each frame cost fewer
  tokens. The dashboard shows the total token count Gemini reported across
  completed runs.

The app ships a **baseline mode** that skips the filter, so you can measure the
saving on your own video. It keeps the 400-frame cap: when more than 400 frames
are sampled, it describes the 400 with the most motion.

### Measured on four sample clips

Four scenarios from NVIDIA's SDG-Warehouse dataset, 1920×1080 at 30 fps, all
synthetic (rendered in Isaac Sim). `python scripts/fetch_sample.py --all`
downloads them (network, no account). After that
`python scripts/measure_filter.py` prints this table offline, with no key. It
ran at the default settings: 1 frame per second, motion threshold 0.02
(`MOTION_THRESHOLD`), 12 frames per request. Every "Filter saved" figure below
depends on that threshold. The fetch script pins each clip to one shard at one
dataset revision and checks its SHA-256, so a download gets the clips these
counts were measured on. At those settings, on the four pinned clips,
`scripts/measure_filter.py` saves its run in
[`docs/filter-results.txt`](docs/filter-results.txt); other clips or settings are
printed, not saved.

| Clip | Decoded | Sampled @1fps | Sent | Requests (filtered → baseline) | Filter saved |
|---|---|---|---|---|---|
| Forklift–shelf collision | 451 | 16 | 2 | 1 → 2 | 88% |
| Warehouse fire | 277 | 10 | 3 | 1 → 1 | 70% |
| Box pickup | 418 | 14 | 3 | 1 → 2 | 79% |
| Forklift near-miss | 300 | 10 | 9 | 1 → 1 | **10%** |
| **Total** | **1,446** | **50** | **17** | | **66%** |

**Two different reductions, and they should not be quoted as one number:**

- **Sampling is content-independent.** These four clips are 30 fps and were
  sampled at 1 fps, which kept 50 of 1,446 frames (96.5% dropped). The share
  follows from the two frame rates, so a 15 fps clip loses less.
- **The motion filter is content-dependent.** Across these four clips it removed
  a further 66% of what survived sampling — but the spread is 10% to 88%. The
  near-miss clip is ten seconds of continuous action with nothing static to
  drop; the collision clip is mostly an undisturbed aisle. Nothing longer than
  30 seconds or filmed by a real camera has been measured.

Combined, 1,446 frames became 17 on these clips. How much the filter drops
depends on the video and on the threshold (0.02 by default).

**So the app measures it for you.** The dashboard shows how many vision requests
your completed runs made (retries not counted) next to what sending every
sampled frame would take, with no 400-frame cap — exact arithmetic on frames
already counted, not a second set of API calls. Failed runs and deleted videos
are left out. When more than 400 frames survive the filter, part of that gap is
the cap's doing, not the filter's. Baseline mode re-runs without the filter, up
to the same cap. A re-run replaces the video's previous frames and incidents, so
to compare outputs, export the incidents first or upload the video a second
time.

## What it does

| | |
|---|---|
| **Bring your own video** | Drag in an MP4. The file stays on your machine. Sent to Gemini: downscaled frames with timestamps, your checks and questions, and the model's own descriptions and answers. |
| **Write your own checks** | A check is a plain-language question plus the kind of answer it expects (yes/no, a count, one of a list, free text). Group them into profiles and pick one per run. |
| **Automatic incidents** | A check that trips at confidence 0.55 or above (a fixed cut-off, not tuned on data) files an incident with the frame attached. Consecutive trips are merged, so an eight-second near-miss is one incident, not eight. |
| **Ask anything** | Free-text questions run over the indexed frame descriptions. The model answers from the descriptions of the frames retrieved for the question, plus any checks that flagged, and cites timestamps; the retrieved frames are shown under the answer, and clicking one seeks the player there. |
| **Dashboard** | Frames skipped, vision requests made (retries not counted), incidents by severity, which checks fire most often. |
| **Opens on a working demo** | The first start with Gemini or Ollama set up analyses one clip in the background, once, so the first screen shows the product working instead of an empty state. It does not run again after you delete it. `SEED_DEMO=0` turns it off. |
| **Export** | CSV, JSON, or POST incidents to any webhook — a ticketing system, a chat workflow, whatever already runs your operation. |

## The stack, and what it costs

| Layer | Choice | Cost |
|---|---|---|
| Vision + text | Gemini Flash-Lite free tier | ₹0, no card |
| Embeddings | `gemini-embedding-001`, 768-dim | ₹0 |
| Decode + motion filter | OpenCV, local | ₹0 |
| Search | numpy cosine over frame embeddings | ₹0 |
| Storage | SQLite | ₹0 |
| UI | React + Vite + Tailwind | ₹0 |

No vector database: a few hundred frames per video makes one pure overhead, and
a cosine scan over a 400×768 matrix is instant. No torch either — embeddings
come from the API, which keeps the install small and the cold start fast.

**Local model alternative:** set `VISION_PROVIDER=ollama` and
`ollama pull moondream`. Frames then go to the Ollama server at
`OLLAMA_BASE_URL` (localhost by default), one per request, and search falls
back to keyword matching. This path has no test against a real Ollama server
and no recorded run in this repo yet.

## Sample footage

Two options, neither of which needs an account:

```bash
python scripts/fetch_sample.py --list      # four scenarios
python scripts/fetch_sample.py             # forklift near-miss, 173 MB
python scripts/fetch_sample.py --all       # one clip per scenario, 237 MB
```

That pulls 1080p CCTV-view footage from NVIDIA's **PhysicalAI
SDG-Warehouse** dataset. The dataset is 18 TiB and its shards are gigabytes
each, but they are WebDataset tars — sequential — so the script streams one and
stops at the first clip instead of downloading the shard.

The footage is **fully synthetic**, rendered in Isaac Sim: no real people, no
privacy question, no consent to chase. Licensed OpenMDW 1.1 — see [NOTICE](NOTICE).

Once a clip is downloaded, **Use a sample clip** in the app hands you that.
With nothing downloaded the button reads **Use a test pattern** and generates
an abstract test pattern instead:
coloured rectangles, one of them moving, no people. That is enough to prove the
pipeline runs, but questions about people will answer zero on it, and the app
says so rather than letting you conclude it is broken.

## Honest limitations

- **It reads frames, not motion.** Sampling at 1 fps means an event shorter than
  about a second can fall between frames. Raise `SAMPLE_FPS` if that matters.
  The 400-frame cap still applies, so when more than 400 frames pass the filter
  it keeps a smaller share of the sampled frames.
- **A vision model is not a safety certification.** It miscounts in clutter and
  it is confident when it is wrong. Every answer sits next to the frame it came
  from precisely so you can check it.
- **"n/a" is load-bearing.** Checks distinguish *"no, the rule is broken"* from
  *"nothing relevant is in this frame"*. Without that distinction every empty
  frame files a false incident — which it did, until it didn't.
- **Confidence comes from the model.** It is a useful sort order, not a
  calibrated probability.
- **One camera at a time.** No multi-camera correlation, no person tracking, no
  live RTSP. Deliberately.
- **No object localisation.** Findings are frame-level: *this frame shows a
  person near a forklift*, not *the forklift is at these pixels*. If you need
  boxes, a trained detector is the right tool.
- **Single user.** SQLite, one process, no auth. Answering a question while an
  analysis is running is slow, because the analysis holds the write lock.

## Tests

```bash
python -m backend.pipeline    # decode, motion filter, frame cap
python -m backend.analysis    # trip rules, incident merging, cosine ranking
python tests/test_api.py      # API surface, upload guards, path confinement
```

None of them need an API key or a network.

## Part of a series — but it stands alone

This is the second of several systems I'm building around one idea: production-
shaped AI that runs on free infrastructure, answers with evidence, and is honest
about what it cannot do.

**It has no dependency on any of the others.** Clone it, add a key, run it. It
does not read another project's database, import another project's code, or
assume anything else is installed. Incidents leave through a CSV, a JSON file or
a webhook you point wherever you like.

| # | Project | Modality |
|---|---|---|
| 1 | [WarehouseOps AI](https://github.com/Harshsoni-anlt/warehouseops-ai) | Text · structured data |
| **2** | **Video incident intelligence** *(this repo)* | **Video · vision** |
| 3 | Voice operations agent | Audio · speech — next |

## License

Apache 2.0. See [NOTICE](NOTICE) for third-party attribution.
