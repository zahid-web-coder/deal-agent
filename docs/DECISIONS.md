# Design decisions

Each one says what was chosen, what was turned down, and why.

### 1. The harness is written by hand, not with LangGraph
The loop is about 200 lines. Writing it means every limit, retry and stop rule is visible and tested. A framework would be the better choice for long-running flows with many branches, approvals and several agents. This has one agent and no branches.

### 2. The model never works out a price
`pricing.py` does all the maths. A model that adds up discounts is right most of the time, and that isn't good enough for money. The model decides *what* to look at; code decides *what it costs*.

### 3. The answer is checked against evidence before it goes out
A deal must point to a quote that a price tool returned in this run. Every rupee amount in the message must appear in a tool result. A price written in a seller note doesn't count, because a seller can write anything there. A rejected answer goes back to the model with the reason, at most three times.

If the choice is right and only the sentence is wrong twice, code writes the sentence. Otherwise a small slip in wording would throw away a correct answer.

### 4. Facts that must be shown are added by code
If a store didn't answer, code adds "Could not check TechTown". The prompt could ask the model to do this, but then it would sometimes forget.

### 5. When a limit is hit, the shopper still gets the best proven price
It's marked as unfinished. An error message would throw away work that is already correct.

### 6. Two tool designs, compared by test
`steps` gives the model small tools: listings, offers, calculate. `compact` gives it one tool that compares every store and offer in code. On the same 12 held tasks, `steps` got 4 of 11 right and `compact` got 12 of 12, so `compact` is the default. `steps` stays in the code for comparison.

### 7. Everything is saved after every step
A crash resumes from the last finished step, and a question to the shopper can be answered later, even after a restart. Both use the same saved state. Tools only read, so running one twice does no harm.

### 8. Prices are never cached
Product search and policies would be safe to cache. Prices aren't: a stale price is the worst mistake this product can make, so the price is read again when the final price is worked out.

### 9. Tests are split into "dev" and "held"
31 tasks may be used to improve the agent. 29 are only for measuring. Tuning on the tasks you report makes the score mean nothing.

### 10. Graders are code, not another model
Every question here has an exact answer: is it the right product, the lowest price, the right policy? A model as judge would add cost and its own mistakes. It would be the right tool for tone or helpfulness, after checking it against human scores.

### 11. The tests are tested too
An agent that already knows the answers must pass all 60 tasks. If it can't, the task is broken. Two careless agents must score badly. If they don't, the graders are too soft.

### 12. A model outage isn't counted as a wrong answer
It's shown separately as "no result". Mixing the two would make the agent look worse on a bad day for the provider, and would hide real drops on a good one.

### 13. A busy model is replaced at once
If a backup model is set, it takes over after one failed try. Trying the first one again and again only makes the shopper wait. Gemini needs a signature on earlier tool calls, so calls made by another model get the value Google documents for this.

### 14. An unknown cost is shown as unknown, not zero
If a model has no price in the table, the dashboard says so and raises an alert.

### 15. SQLite, not Postgres or Redis
One file is enough for one server, and anyone can run the project without setting anything up. With several servers, traces would move to Postgres, and the rate limit to Redis, because it now lives in memory.

### 16. Policy search uses words, with embeddings as an option
There are 27 short passages, and word search finds the right one in the top 3 for all 24 test questions. Embeddings can be switched on for a larger or less tidy set. The two rankings are merged by position, because their scores are on different scales.

### 17. The 3D street shows real events
It moves only when the server reports a step. Everything it shows is also written on the page, so the page works without 3D and with a screen reader.

### 18. Code guards only what could hurt a shopper
A wrong price, a guessed shoe size and a hidden store failure are blocked in code. Style, tone and asking one question too many are left to the prompt. A rule for every small mistake of a small model would make the agent stiff with a good one.

### 19. Fix the tool before the prompt
Several failures looked like a weak model but came from a tool: a search that hid the product when the category was wrong, similar products listed next to an exact match, and an error that didn't name the field to fix. Fixing the tool helps every model.

### 20. Read the failures, including the ones that look like the agent's fault
One failed task was a mistake in the grader: it expected "5 to 7 days" and rejected "5-7 days". Changing the prompt for that would have been wasted work.
