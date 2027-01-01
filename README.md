# Deal agent

**[See it live](https://zahid-deal-agent.vercel.app)**. It replays real runs, so it needs no key and costs nothing. To ask your own question, run it on your computer.

An AI shopping agent that finds the lowest **final** price for a product, after coupons, card offers, gift cards and delivery. It comes with its own harness, 60 test tasks, and a trace of every step.

![The deal agent finding the lowest price, by day](docs/screenshot.png)

<details><summary>The same street at night</summary>

![The same answer at night, with the moon and lit windows](docs/screenshot-night.png)

</details>

**The main idea: the model decides what to check, and code decides what it costs.** A wrong price is the worst mistake a shopping agent can make. So the model never does the maths, and every answer is compared with what the tools really returned before a shopper sees it.

This is a personal project. All stores, banks, products and prices are made up, and it has no real users.

## Results

<!-- results -->
| Model | Tools | Prompt | Tasks | Passed | Likely range | Wrong prices shown | Steps | Typical time | Cost per pass |
|---|---|---|---|---|---|---|---|---|---|
| gemini-3.1-flash-lite | compact | v2 | held | 29/29 (100%) | 88%–100% | 0 | 2.9 | 3.7 s | $0.0012 |
| gemini-3.1-flash-lite | compact | v2 | dev (2 had no result) | 29/29 (100%) | 88%–100% | 0 | 3.1 | 3.3 s | $0.0013 |
| gemini-3.1-flash-lite | compact | v2 | held, 12 tasks | 12/12 (100%) | 76%–100% | 0 | 3.1 | 2.6 s | $0.0013 |
| gemini-3.1-flash-lite | steps | v2 | held, 12 tasks (1 had no result) | 4/11 (36%) | 15%–65% | 0 | 9.3 | 42.5 s | $0.0175 |
| gemini-3.5-flash-lite | compact | v2 | held, 12 tasks | 12/12 (100%) | 76%–100% | 0 | 3.2 | 2.3 s | $0.0017 |
| granite4.1:3b | compact | v2 | held | 22/29 (76%) | 58%–88% | 0 | 3.7 | 5.6 s | free, local |
| granite4.1:3b | compact | v1 | held | 20/29 (69%) | 51%–83% | 0 | 3.4 | 4.8 s | free, local |
| granite4.1:3b | compact | v2 | dev | 25/31 (81%) | 64%–91% | 0 | 3.3 | 5.0 s | free, local |
| granite4.1:3b | compact | v1 | dev | 17/31 (55%) | 38%–71% | 0 | 3.9 | 5.2 s | free, local |
<!-- /results -->

- **dev** tasks were used to improve the agent. **held** tasks were not, so trust those more.
- Each task was run once, to stay on a free tier. A model can pass once and fail the next time, so run `--trials 3` before trusting a single point.
- **Cost** is what a paid key would cost. The runs themselves used the free tier.
- **Likely range** is where the true pass rate probably lies (95% Wilson interval). The test set is small, so the range is wide.
- **Wrong prices shown** counts answers whose price could not be worked out again from scratch.

**Why this needs an agent:** a shopper who goes to the store with the lowest listed price, and then uses its best offers, still pays too much in 18 of the 46 buying tasks.

<!-- findings -->
**What the tests showed**

- **Tool design mattered most.** With small step-by-step tools (`steps`), Gemini got 4 of 11 right. With one tool that compares every store and offer in code (`compact`), it got all 12, using 81% fewer input tokens. Same model, same prompt, same tasks. With the small tools it often skipped a store or an offer, or ran out of its 12 steps.
- **The better prompt helped less than it first seemed.** On the dev tasks, prompt v2 took the small model from 17 to 25 of 31. On the held tasks it went from 20 to 22 of 29, which could be chance (p = 0.69). Much of the dev gain came from tuning on those tasks.
- **The checks matter most with a weak model.** In 120 runs, the 3-billion-parameter model wrote a wrong amount in 8, such as ₹6,033 for a ₹63,349 laptop, and guessed a shoe size 7 times. All were blocked. Gemini did neither.
- **Hung model calls are the main cause of slow answers.** A typical Gemini call on the free tier takes 0.9 s, but about 1 in 8 took around 30 s, and a few never answered. Google's own error said the model was "currently experiencing high demand". Three tasks ended with no result because of this. The app now retries after 12 s instead of waiting.
<!-- /findings -->

**Under load:** 1,000 simulated shoppers, 100 at once, all got the right answer at about 90 answers a second. The model was scripted for this test, so it measures this code and not a real model.

**Policy search:** the right passage is in the top 3 for all 24 test questions, and first for 88%. I fixed one problem using these same questions, so expect a little less on new ones.

## Run it

You need Python 3.12.

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env
.venv/bin/uvicorn deal_agent.api:create_app --factory --port 8000
```

Then open http://localhost:8000. In `.env`, choose a model:

- **Gemini:** set `DEAL_MODEL=gemini:gemini-3.1-flash-lite` and add your key.
- **On your own computer, no key:** install [Ollama](https://ollama.com), run `ollama pull granite4.1:3b`, and set `DEAL_MODEL=ollama:granite4.1:3b`. Start it with `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`, because the default is too short.
- **No model at all:** `.venv/bin/python scripts/demo_server.py` runs the page with a scripted agent on port 8765.

With Docker:

```bash
docker build -t deal-agent . && docker run --env-file .env -e ADMIN_TOKEN=choose-one -p 8000:8000 deal-agent
```

## The public page

`app.py` is the version on Vercel. It has no model key, so it replays the runs in `deal_agent/recorded.json`. To record new ones with the model in your `.env` (about 20 requests):

```bash
.venv/bin/python scripts/record_demo.py
```

With `DEAL_ONLINE=1` and a key, the same app takes live questions: each visitor sees only their own runs, and there are limits per person and per day.

## How it works

```mermaid
flowchart LR
    S[Shopper] --> A[Web app]
    A --> H[Harness]
    H <--> M[Model]
    H --> T[Tools]
    T --> ST[4 stores]
    T --> P[Store policies]
    T --> C[Price rules]
    H --> V{Answer check}
    V -- matches the evidence --> S
    V -- does not match --> M
    H --> R[(Traces)]
    R --> D[Health page and alerts]
    E[60 test tasks] --> H
```

1. The model picks a tool. The harness checks the inputs, runs it, and returns a short result.
2. This repeats until the model submits an answer or a limit is reached: steps, tool calls, time, cost, or the same call again and again.
3. The answer is checked. A deal must point to a real quote, and every amount in the message must come from a tool. If not, it goes back with the reason.
4. If the run stops early, the shopper still gets the best price already proven, marked as unfinished.

| Part | What it does |
|---|---|
| [`harness.py`](deal_agent/harness.py) | The loop, limits, saving after every step, carrying on after a crash or a question |
| [`tools.py`](deal_agent/tools.py) | The tools, input checks, and the answer check |
| [`pricing.py`](deal_agent/pricing.py) | The only place a final price is worked out |
| [`models.py`](deal_agent/models.py) | One client for Gemini, OpenAI and Ollama, with retries, pacing and a fallback model |
| [`policies.py`](deal_agent/policies.py) | Policy search by words, with embeddings as an option |
| [`tracing.py`](deal_agent/tracing.py), [`monitor.py`](deal_agent/monitor.py) | A row for every call, then numbers and alerts |
| [`api.py`](deal_agent/api.py) | The web app: live progress on a 3D street with day and night, a question limit per person, and a daily spend limit |
| [`evals/`](deal_agent/evals) | The tasks, graders, runner and comparison |

**New here? Read [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).** It explains every part in simple words, with one question from start to finish. The reasons behind each choice are in [docs/DECISIONS.md](docs/DECISIONS.md).

## Test it

```bash
.venv/bin/pytest -q                                             # unit tests, no key
.venv/bin/python -m deal_agent.evals.run --agent reference      # are the 60 tasks solvable? no key
.venv/bin/python -m deal_agent.evals.run --split held --trials 3
.venv/bin/python -m deal_agent.evals.run --compare old.json new.json
```

On GitHub, two checks run by themselves:

- **On every change:** the unit tests, the 60 tasks with the reference agent, policy search and a load test. No key needed.
- **When the prompt, tools, harness or models change:** 12 dev tasks with real Gemini models, compared with the saved result. It fails if two or more tasks get worse, if any answer shows a wrong price, or if one hides a store that didn't respond. It uses dev tasks, so the held tasks stay unseen.

The last command above fails if the score drops, or if any answer shows a wrong price or hides a store that didn't respond. For a free tier, add `--rpm 12`.

The tasks cover single products, needs such as "16GB RAM under ₹70,000", offers that can't be combined, stores that fail, prices that change, things that don't exist, missing details, policy questions, hostile seller notes, and requests that aren't about shopping.

## What it doesn't do

- **No real stores.** Matching the same product across real sites isn't solved here, and it's probably the hardest part of a real version.
- **Few tasks.** 60 are enough to see large changes, not small ones.
- **One server.** The limit per person lives in memory. Several servers would need shared storage for it.
- **English only.**

## Licences

The page uses [three.js](https://threejs.org) (MIT), and the fonts Bricolage Grotesque and DM Mono (SIL Open Font License). The 3D street and the product pictures were made in Blender with [`build_street.py`](web-src/build_street.py) and [`build_products.py`](web-src/build_products.py).
