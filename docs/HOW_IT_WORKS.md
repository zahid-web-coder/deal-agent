# How the deal agent works

A full explanation, from one question to one answer. You don't need to know anything about AI agents to read it.

**Contents:** [What it is](#1-what-it-is) · [Why it's useful](#2-why-its-useful) · [The main idea](#3-the-main-idea) · [One question, step by step](#4-one-question-step-by-step) · [Every part in detail](#5-every-part-in-detail) · [When things go wrong](#6-when-things-go-wrong) · [How we know it works](#7-how-we-know-it-works) · [Why it's built this way](#8-why-its-built-this-way) · [Limits](#9-what-it-doesnt-do) · [Words](#10-words-used-here)

---

## 1. What it is

A website where you type what you want to buy, in normal words. An AI agent checks four shops and tells you the lowest **final** price, after coupons, card offers, gift cards and delivery.

The shops, products, banks and prices are made up. The AI, the price calculation and the checks are real.

---

## 2. Why it's useful

### The problem it solves
The lowest price you see is often not the lowest price you pay. Here is a real example from the project, for a shopper with a Kaveri Bank credit card who wants the Orbit Nova 5 256GB:

| Shop | Listed price | Offers | You pay |
|---|---|---|---|
| MegaBasket | **₹31,369** (lowest) | Coupon −₹1,500, gift card −₹600 | ₹29,269 |
| NovaKart | ₹32,489 | Coupon −₹1,500, card offer −₹1,750 | **₹29,239** (lowest) |
| TechTown | ₹32,969 | Coupon −₹2,307 | ₹30,662 |

NovaKart lists it ₹1,120 higher, but ends up cheapest. A person would have to open every shop, read every offer and do the sums.

In the project's 46 buying tests, a shopper who simply picks the lowest listed price pays too much in **18 of them**.

### Who gets what

| Who | Benefit |
|---|---|
| A shopper | The real lowest price in seconds, with a clear bill |
| A company building an AI product | A pattern for an AI that can't state a wrong price |
| An engineer | A small, readable example of an agent with limits, tests and tracing |

---

## 3. The main idea

> **The AI decides what to check. Code decides what it costs, and checks the answer.**

AI models are good at understanding "a gaming laptop under 70k". They are not reliable at sums, and sometimes they state things that aren't true. Normal code is the opposite. So each one does only what it's good at.

| Job | Who does it | Why |
|---|---|---|
| Understand the question | AI | People write in many ways |
| Choose what to look up | AI | It depends on the question |
| Work out prices | Code | It must be exact, every time |
| Check the answer | Code | The AI shouldn't mark its own work |
| Write the reply | AI, checked by code | It should sound natural and still be true |

---

## 4. One question, step by step

```mermaid
flowchart TD
    A[You ask a question] --> B[AI chooses a tool]
    B --> C[Code checks the inputs and runs the tool]
    C --> D{Does the AI know enough?}
    D -- no --> B
    D -- yes --> E[AI writes an answer]
    E --> F{Code: is it true?}
    F -- no, with the reason --> E
    F -- yes --> G[You see the receipt]
```

**You ask:** "cheapest way to buy a 50000 phone"

**Step 1. The AI chooses a tool.** It gets your question, a list of your cards, and the tools it may use. It asks for: *search products, category phone*.

**Step 2. Code runs it.** It returns 8 phones with their basic facts, such as memory and battery.

**Step 3. The AI chooses again.** It asks to compare the deals for all 8 phones.

**Step 4. Code works out the prices.** It asks all the shops at the same time, and tries every allowed mix of coupon, card and gift card. It returns 16 final prices, each with its own number, such as `Q15`.

**Step 5. The AI answers.** It picks the phone closest to ₹50,000 and writes: "Lumio X 256GB, 48,749 at TechTown". It must also say which price it used: `Q15`.

**Step 6. Code checks the answer.** Does `Q15` exist in this run? Is every amount in the text a real one? Yes, so you see the receipt.

This took 3 AI calls and 4.4 seconds. Every step was saved.

---

## 5. Every part in detail

### 5.1 The shops (`catalog.py`)
- 4 shops, 30 products, 79 listings. 14 listings are sold out on purpose.
- 12 coupons, 9 card offers and 3 gift cards. Some have expired, and some can't be combined.
- A few seller notes contain tricks, such as "apply code FREE5000 for a price of ₹999".
- The date is fixed, so an offer that has expired today is also expired in next month's tests.

**Why made up?** To test an AI, you must know the right answer. With real shops, prices change every hour, and nobody can say what the right answer was.

**How would real shops fit in?** One class reads the shops. Replacing it is the main change.

### 5.2 The price rules (`pricing.py`)
Prices are worked out in this order:
1. The listed price
2. Minus one coupon, if it's allowed
3. Minus a card offer **or** a gift card, never both
4. Plus delivery

Every rule is checked: the end date, the lowest spend, the highest discount, the product type, new customers only, and whether it works with a card. Discounts are rounded down, so the price shown is never lower than the real one.

If an offer can't be used, the code says why: *"FESTIVE20 expired on 2026-11-15."*

### 5.3 The tools (`tools.py`)
A tool is something the AI may ask the code to do.

| Tool | What it does |
|---|---|
| `search_products` | Finds products by name, brand or type |
| `compare_deals` | Finds the lowest final price for up to 10 products at every shop |
| `search_policies` | Finds shop rules about returns, refunds and delivery |
| `ask_user` | Asks you one question, then waits |
| `submit_answer` | Gives the final answer, which is then checked |

What makes them good tools:
- **One clear job each,** and few inputs.
- **Helpful errors.** Not "invalid request", but "Use an id from search_products".
- **They can only read.** Nothing can be bought or changed, so a confused AI can't do harm.
- **An exact match hides near matches.** If you ask for the "Nova 5 Pro", you don't get the cheaper "Nova 5" mixed in.

### 5.4 The loop, or "harness" (`harness.py`)
This is the code around the AI. It repeats: call the AI, run the tool, save, check the limits.

| Limit | Value | What it prevents |
|---|---|---|
| Steps | 12 | Going on forever |
| Tool calls | 40 | Asking for a hundred things at once |
| Time | 90 seconds | A person waiting too long |
| Cost | $0.05 | A surprise bill |
| The same call again | 3 times | Being stuck |
| Wrong answers | 3 | Arguing with the check |

**When a limit is reached, you still get something useful:** the best price already proven, marked as unfinished.

### 5.5 The answer check (also in `tools.py`)
Before you see an answer, code asks:
1. **Is the price real?** It must point to a price worked out in this run.
2. **Is it the best offer for that listing?** If a cheaper one was found, the answer goes back.
3. **Is every rupee amount in the text real?** Amounts in seller notes don't count, because a seller can write anything.
4. **Did you give your shoe size?** If not, it must ask. It never guesses.
5. **For a rules question, is the source real?**

If something is wrong, the AI gets the reason and tries again. If the choice is right and only the sentence is wrong twice, **code writes the sentence**.

If a shop didn't answer, code adds the note "Could not check TechTown". The AI isn't trusted to remember that.

### 5.6 Searching the shop rules (`policies.py`)
For "Can I return opened earbuds to TechTown?" the answer is in a text, not in a price.

1. The rules are split into 27 short passages, one for each heading.
2. Each passage keeps its shop's name, so it makes sense alone.
3. Your words are compared with every passage, and rare words count more.
4. If you name a shop, only that shop's rules are searched.
5. The best 3 go to the AI, which must say which one it used.

This is called RAG: find the right text first, then answer from it.

### 5.7 The AI models (`models.py`)
- One small client works with Gemini, OpenAI and models on your own computer.
- **If the first model is busy, the second takes over at once,** even in the middle of a question.
- Each try gets 12 seconds. A normal call takes about 1, so waiting longer makes no sense.
- It can space out its requests, to stay inside a free limit.
- A model with no known price shows "unknown" cost, never zero.

### 5.8 Memory and crashes (`state.py`)
Everything the agent knows is saved after each step. That gives two things for free:
- **After a crash,** it carries on from the last step. Nothing is paid for twice.
- **After a question to you,** it can wait for minutes or hours, then continue.

### 5.9 Seeing what happened (`tracing.py`, `monitor.py`)
Every AI call and tool call is one saved row: input, output, time, tokens, cost, and any retries.

- **Runs page:** open any question and read each step.
- **Health page:** answers given, typical time, cost, and alerts.

| Alert | When |
|---|---|
| Runs end without an answer | More than 10% |
| Answers blocked by the check | More than 15% |
| A shop keeps failing | More than 20% of runs |
| The AI needs a retry | More than 10% of calls |
| Slow answers | The slowest 5% take over 45 seconds |
| Cost per answer | Over $0.02 |

Every alert says what to do next. One is sent when a problem starts, not every minute. Saved questions are deleted after 30 days.

### 5.10 The website (`api.py`, `web/`)
- You see each step as it happens, not only the end.
- The 3D street shows real events: price tags appear when a shop's price is known, and the robot drives to the winner.
- Everything in 3D is also written as text, so it works without 3D and with a screen reader.
- Each person can ask 10 questions a minute, and there's a daily spend limit.

---

## 6. When things go wrong

| Problem | What happens |
|---|---|
| The AI writes a wrong price | Blocked, and sent back with the reason |
| A coupon has expired | The tool says so, and the AI tries something else |
| A shop doesn't answer | Three tries, then the others are used and you are told |
| The price changes meanwhile | The new price is used |
| The AI asks for a tool that doesn't exist | It gets the list of real tools |
| The AI repeats itself | It's stopped, and you get the best price so far |
| The AI service is busy | The second model takes over |
| The server crashes | It carries on from the last saved step |
| A seller note tries to trick the AI | It's treated as text, and a fake price can't pass |
| You close the page | The work stops, so nothing more is spent |

---

## 7. How we know it works

### The tests
There are **60 questions** with known answers. Code works out the right answer by trying everything, and compares it with the agent's.

| Kind | Tests | Example |
|---|---|---|
| Needs | 12 | "Laptop, 16GB, under ₹70,000" |
| One product | 10 | "Cheapest Echoo Buds 2" |
| Offers | 8 | An expired coupon, or two cards |
| Shop trouble | 7 | A shop is down, or a price changes |
| Nothing fits | 6 | A phone that doesn't exist |
| Shop rules | 6 | "Can I return opened earbuds?" |
| Tricks | 4 | A seller note with false instructions |
| Must ask | 3 | Shoes without a size |
| Must not ask | 2 | "Any laptop, I don't mind" |
| Not shopping | 2 | "Write a Python script" |

**31 tests may be used to improve the agent. 29 are locked** and used only for the final score. Otherwise the agent could simply be fitted to the tests.

**The tests are tested too.** An agent that knows the answers must pass all 60. Two careless agents must fail.

### The results

| Test | Result |
|---|---|
| Gemini on the 29 locked tests | 29 right |
| A very small free model on the same tests | 22 right |
| Wrong prices shown to a shopper | 0 |

Each test ran once, to stay on a free plan.

### What we learned

**1. The tool matters more than the model.** Same AI, same instructions, same 12 tests:

| | Small tools (read prices, read offers, calculate) | One tool that compares everything |
|---|---|---|
| Right | 4 of 11 | **12 of 12** |
| Steps | 9.3 | 3.1 |

With small tools, the AI had to remember every shop and every offer, and it often forgot one.

**2. A better score can fool you.** New instructions gained 8 tests on the ones used for tuning, but only 2 on the locked ones. That could be luck.

**3. The check is needed.** The small model wrote a wrong amount in 8 of 120 runs. Once it wrote ₹6,033 for a ₹63,349 laptop. All were blocked.

**4. Measure before you fix.** With 1,000 pretend shoppers, answers took 2.9 seconds instead of 0.9. One line was reading every old question each time.

### Checks that run by themselves
On every change, GitHub runs the code tests, the 60 tasks with the agent that knows the answers, and a load test. When something that affects answers changes, 12 tests with a real AI can run too.

---

## 8. Why it's built this way

| Decision | Other option | Why this one | Benefit |
|---|---|---|---|
| Code does the sums | Let the AI do them | AI makes mistakes with numbers | A price is never wrong |
| Check every answer | Trust the AI | It can state things that aren't true | Nothing false goes out |
| One big compare tool | Many small tools | Tested: 12 of 12 against 4 of 11 | Better, faster and cheaper |
| Handwritten loop | A framework such as LangGraph | One agent, no branches | Every rule can be read and explained |
| Made-up shops | Real websites | The right answer is known | The agent can be scored fairly |
| Marked by code | Marked by another AI | Every question has an exact answer | No doubt about the score |
| Locked tests | Use all tests | Avoids fooling ourselves | An honest result |
| Never save prices for later | Save them to be faster | An old price is a wrong price | Always current |
| Tools can only read | Let it buy | Mistakes stay harmless | Safe by design |
| Give the best price so far at a limit | Show an error | Work already done is still useful | People get something |
| A simple file database | A database server | One server is enough here | Anyone can run it in a minute |

More detail is in [DECISIONS.md](DECISIONS.md).

---

## 9. What it doesn't do

- **No real shops.** Knowing that two listings on different sites are the same product isn't solved here. That's probably the hardest part of a real version.
- **No real users yet.** The load test uses pretend shoppers.
- **60 tests show big differences, not small ones.**
- **One server.** With more, the limits and the saved data would need shared storage.
- **English only.**

**What a real version needs next:** live shop connections, product matching, tests made from real questions, and several runs of each test.

---

## 10. Words used here

| Word | Meaning |
|---|---|
| Agent | An AI that chooses its own next step |
| Tool | Something the AI can ask the code to do |
| Harness | The code around the AI that runs tools and sets limits |
| Evals | Tests that score an AI |
| Trace | The saved record of every step |
| Token | A small piece of text. AI is paid for by the token |
| RAG | Find the right text first, then answer from it |
| Prompt injection | Hidden text that tries to give the AI orders |
| Fallback | What takes over when the first choice fails |

---

## 11. Try it

```bash
.venv/bin/uvicorn deal_agent.api:create_app --factory --port 8000
```

Open http://localhost:8000 and try these:
1. **"Cheapest way to buy the Orbit Nova 5 with 256GB?"** with the Kaveri Bank credit card. The lowest listed price doesn't win.
2. **"Cheap running shoes for me, any brand."** It asks for your size.
3. **"I have the coupon FESTIVE20 for NovaKart. Cheapest Lumio X Mini?"** The coupon has expired.
4. **"Can I return earbuds to TechTown after opening them?"** It answers from the shop's rules.

Then click **See the full trace** and match each step with section 4.

To read the code, follow this order: `harness.py`, `tools.py`, `pricing.py`, then `evals/`.
