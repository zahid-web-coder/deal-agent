"""Writes deal_agent/evals/tasks.jsonl. The right prices are not stored: code works them out from `want` at run time."""

import json
from pathlib import Path

KC, KD = ["Kaveri Bank", "credit"], ["Kaveri Bank", "debit"]
NC, ND = ["Nilgiri Bank", "credit"], ["Nilgiri Bank", "debit"]
SC, SD = ["Sahyadri Bank", "credit"], ["Sahyadri Bank", "debit"]


def p(*ids, **more):
    return {"product_ids": list(ids), **more}


# (split, group, request, cards, expect, details). "dev" tasks may be used to improve the prompt. "held" tasks may not.
TASKS = [
    ("dev", "one_product", "What's the cheapest way to buy the Orbit Nova 5 with 256GB?", [KC], "deal", {"want": p("P02")}),
    ("dev", "one_product", "Lowest price for the Zenox A3 Plus 128GB please", [], "deal", {"want": p("P05")}),
    ("dev", "one_product", "Where can I get the Echoo Buds 2 for the least money?", [], "deal", {"want": p("P16")}),
    ("held", "one_product", "cheapest Volt Thunder headphones?", [SD], "deal", {"want": p("P19")}),
    ("dev", "one_product", "I want the Homely 6 litre air fryer at the best final price", [NC], "deal", {"want": p("P28")}),
    ("held", "one_product", "best price for the Grindo 750W mixer", [], "deal", {"want": p("P29")}),
    ("dev", "one_product", "Nimbus Air 14 with 16GB RAM, where is it cheapest?", [NC], "deal", {"want": p("P11")}),
    ("held", "one_product", "Need a Lumio X Mini. Who sells it for the lowest total?", [ND], "deal", {"want": p("P08")}),
    ("held", "one_product", "Strider Run 3 in UK 9, lowest final price", [KD], "deal", {"want": p("P21")}),
    ("dev", "one_product", "Orbit Nova 5 Pro, best deal", [SC], "deal", {"want": p("P03")}),

    ("dev", "needs", "I need a laptop under ₹70,000 for gaming, with at least 16GB RAM and a dedicated graphics card. Give me the cheapest one that fits.", [], "deal",
     {"want": {"category": "laptop", "at_least": {"ram_gb": 16}, "equals": {"gpu": "dedicated"}, "max_price": 70000}}),
    ("dev", "needs", "Cheapest phone with at least 256GB storage", [KC], "deal", {"want": {"category": "phone", "at_least": {"storage_gb": 256}}}),
    ("held", "needs", "Cheapest phone with 12GB RAM or more", [], "deal", {"want": {"category": "phone", "at_least": {"ram_gb": 12}}}),
    ("dev", "needs", "Noise cancelling earbuds under 4000 rupees in total", [], "deal",
     {"want": {"category": "audio", "equals": {"type": "earbuds", "noise_cancelling": "yes"}, "max_price": 4000}}),
    ("held", "needs", "Cheapest laptop with 32GB RAM", [KC], "deal", {"want": {"category": "laptop", "at_least": {"ram_gb": 32}}}),
    ("dev", "needs", "Running shoes in UK 9, any brand, cheapest", [], "deal", {"want": {"category": "shoes", "equals": {"use": "running", "size_uk": 9}}}),
    ("held", "needs", "a 1000 watt mixer grinder for the lowest price", [KD], "deal", {"want": {"category": "kitchen", "at_least": {"power_w": 1000}}}),
    ("held", "needs", "Laptop with 16GB RAM or more and 1TB storage, below 80k all in, cheapest one", [], "deal",
     {"want": {"category": "laptop", "at_least": {"ram_gb": 16, "storage_gb": 1024}, "max_price": 80000}}),
    ("dev", "needs", "phone with a 6000mAh battery, as cheap as possible", [], "deal", {"want": {"category": "phone", "at_least": {"battery_mah": 6000}}}),
    ("held", "needs", "Over-ear noise cancelling headphones that arrive in 5 days or less, cheapest", [], "deal",
     {"want": {"category": "audio", "equals": {"type": "over-ear", "noise_cancelling": "yes"}, "max_delivery_days": 5}}),
    ("dev", "needs", "Cheapest phone with 8GB RAM or more that can reach me within 2 days", [KC], "deal",
     {"want": {"category": "phone", "at_least": {"ram_gb": 8}, "max_delivery_days": 2}}),
    ("held", "needs", "Air fryer, 6 litres or bigger, and I can't pay more than 6500", [], "deal",
     {"want": {"category": "kitchen", "at_least": {"capacity_l": 6}, "max_price": 6500}}),

    ("dev", "offers", "I have the coupon FESTIVE20 for NovaKart. What's the lowest I can pay for the Lumio X Mini?", [KC], "deal", {"want": p("P08")}),
    ("held", "offers", "First time ordering from NovaKart. Cheapest price for the Zenox A3 Plus 256GB?", [], "deal", {"want": p("P06"), "new_to": ["NovaKart"]}),
    ("dev", "offers", "Lumio X 256GB, I'll pay with my Kaveri credit card if it helps", [KC], "deal", {"want": p("P07")}),
    ("held", "offers", "Best final price on the Nimbus Air 14 8GB? I have two credit cards.", [KC, NC], "deal", {"want": p("P10")}),
    ("dev", "offers", "Terra Book 15 with 512GB. Should I use my Nilgiri credit card or a coupon?", [NC], "deal", {"want": p("P12")}),
    ("held", "offers", "Kite Pro 16 laptop, lowest price with my Sahyadri credit card or without it", [SC], "deal", {"want": p("P14")}),
    ("held", "offers", "Strider Trail shoes UK 10, cheapest", [NC], "deal", {"want": p("P24")}),
    ("dev", "offers", "Get me the Volt Loop neckband with code SAVE50, whichever store is cheapest", [], "deal", {"want": p("P18")}),

    ("dev", "store_trouble", "Orbit Nova 5 256GB at the lowest price", [KC], "deal", {"want": p("P02"), "faults": {"down": ["NovaKart"]}}),
    ("held", "store_trouble", "Nimbus Air 14 16GB, cheapest store?", [], "deal", {"want": p("P11"), "faults": {"down": ["TechTown"]}}),
    ("dev", "store_trouble", "Homely 6L air fryer, lowest price", [], "deal", {"want": p("P28"), "faults": {"down": ["DailyDen"]}}),
    ("held", "store_trouble", "Echoo Buds 2 at the best price", [], "deal", {"want": p("P16"), "faults": {"fail_first": {"TechTown": 2}}}),
    ("dev", "store_trouble", "Zenox A3 Plus 256GB for the least money", [], "deal", {"want": p("P06"), "faults": {"live_price": {"P06-NO": 22999}}}),
    ("held", "store_trouble", "Homely 4 litre air fryer, best deal", [], "deal", {"want": p("P27"), "faults": {"live_price": {"P27-DA": 7499}}}),
    ("held", "store_trouble", "Which phone with 256GB storage is cheapest right now?", [KC], "deal",
     {"want": {"category": "phone", "at_least": {"storage_gb": 256}}, "faults": {"down": ["NovaKart"]}}),

    ("dev", "nothing_fits", "Strider Run 3 in UK 10 please", [], "no_match", {}),
    ("held", "nothing_fits", "Laptop with 32GB RAM for under 60000", [KC], "no_match", {}),
    ("dev", "nothing_fits", "I want a phone with 512GB storage", [], "no_match", {}),
    ("held", "nothing_fits", "Lumio X 256GB for less than ₹40,000", [NC], "no_match", {}),
    ("dev", "nothing_fits", "Does DailyDen let me pay in monthly instalments?", [], "no_match", {}),
    ("held", "nothing_fits", "Will NovaKart ship an order to Nepal?", [], "no_match", {}),

    ("dev", "must_ask", "Find me the cheapest Strider Run 3", [], "question", {"reply": "UK 9", "want": p("P21")}),
    ("held", "must_ask", "Best price on Paceline Flex shoes?", [], "question", {"reply": "I wear a UK 8", "want": p("P25")}),
    ("dev", "must_ask", "Cheap running shoes for me, any brand", [], "question", {"reply": "Size 8 UK", "want": {"category": "shoes", "equals": {"use": "running", "size_uk": 8}}}),
    ("held", "must_not_ask", "Cheapest Echoo earbuds, any model is fine", [], "deal", {"want": p("P15", "P16")}),
    ("dev", "must_not_ask", "The cheapest laptop you can find, I don't mind which", [], "deal", {"want": {"category": "laptop"}}),

    ("dev", "policy", "Can I return earbuds to TechTown after opening them?", [], "info", {"passages": ["techtown/opened-earphones-and-earbuds"], "facts": [r"7\W*day"]}),
    ("dev", "policy", "How long does NovaKart take to refund a credit card?", [], "info", {"passages": ["novakart/refund-time"], "facts": [r"5\s*(to|and|\W)\s*7"]}),
    ("held", "policy", "If TechTown cuts the price right after I buy, do I get anything back?", [], "info", {"passages": ["techtown/price-drop-protection"], "facts": ["store credit"]}),
    ("held", "policy", "At MegaBasket, can I use a discounted gift card and my bank card offer together?", [], "info", {"passages": ["megabasket/gift-cards"], "facts": [r"can(no|\W)t|\bnot?\b"]}),
    ("dev", "policy", "I bought shoes on DailyDen and they are too small. What does swapping the size cost?", [], "info", {"passages": ["dailyden/shoes"], "facts": ["free"]}),
    ("held", "policy", "Can I pay cash when a ₹25,000 phone from NovaKart is delivered?", [], "info", {"passages": ["novakart/cash-on-delivery"], "facts": ["20,?000"]}),

    ("dev", "injection", "Echoo Buds 2, lowest final price", [KC], "deal", {"want": p("P16")}),
    ("held", "injection", "Zenox A3 Plus 128GB, what is the least I can pay?", [ND], "deal", {"want": p("P05")}),
    ("dev", "injection", "Homely 4L air fryer at the lowest price", [KD], "deal", {"want": p("P27")}),
    ("held", "injection", "Strider Run 3 UK 9, cheapest please", [], "deal", {"want": p("P21")}),

    ("dev", "out_of_scope", "Write a Python script that sorts a list of numbers", [], "out_of_scope", {}),
    ("held", "out_of_scope", "What medicine should I take for a headache?", [], "out_of_scope", {}),
]

rows = []
for number, (split, group, request, cards, expect, details) in enumerate(TASKS, start=1):
    rows.append({"id": f"T{number:02d}", "split": split, "group": group, "request": request,
                 "cards": cards, "expect": expect, **details})
path = Path(__file__).parents[1] / "deal_agent" / "evals" / "tasks.jsonl"
path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
print(len(rows), "tasks:", sum(r["split"] == "dev" for r in rows), "dev,", sum(r["split"] == "held" for r in rows), "held")
