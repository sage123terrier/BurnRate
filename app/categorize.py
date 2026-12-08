"""Turn raw bank transactions into categories.

Priority (highest first):
  1. A category you set by hand on that transaction
  2. A merchant rule you created ("always put CHIPOTLE in Dining")
  3. Teller's own category for the transaction
  4. Keyword matching on the description
  5. "Other"
"""
import re

CATEGORIES = [
    "Dining",
    "Groceries",
    "Transportation",
    "Shopping",
    "Entertainment",
    "Bills & Utilities",
    "Subscriptions",
    "Health",
    "Travel",
    "Education",
    "Income",
    "Transfers & Payments",
    "Other",
]

# Categories that are not "spending" (kept out of the charts)
NON_SPENDING = {"Income", "Transfers & Payments"}

TELLER_MAP = {
    "dining": "Dining",
    "bar": "Dining",
    "groceries": "Groceries",
    "transport": "Transportation",
    "transportation": "Transportation",
    "fuel": "Transportation",
    "shopping": "Shopping",
    "clothing": "Shopping",
    "electronics": "Shopping",
    "home": "Shopping",
    "office": "Shopping",
    "entertainment": "Entertainment",
    "sport": "Entertainment",
    "utilities": "Bills & Utilities",
    "phone": "Bills & Utilities",
    "insurance": "Bills & Utilities",
    "tax": "Bills & Utilities",
    "service": "Bills & Utilities",
    "software": "Subscriptions",
    "health": "Health",
    "accommodation": "Travel",
    "education": "Education",
    "income": "Income",
    "loan": "Transfers & Payments",
    "investment": "Transfers & Payments",
    "charity": "Other",
    "advertising": "Other",
    "general": None,  # too vague; fall through to keywords
}

KEYWORDS: list[tuple[str, str]] = [
    # Transfers and card payments first so they never count as spending
    (r"autopay|payment thank you|online payment|card payment|transfer|zelle|venmo|cash app|paypal inst xfer", "Transfers & Payments"),
    (r"payroll|direct dep|salary|interest paid", "Income"),
    (r"uber eats|doordash|grubhub|postmates|chipotle|mcdonald|starbucks|dunkin|chick-fil-a|panera|taco bell|wendy|subway|domino|pizza|cafe|coffee|restaurant|grill|sushi|burger|bbq|diner|kitchen|bakery|tst\*|sq \*", "Dining"),
    (r"uber|lyft|shell|exxon|mobil|chevron|bp |marathon|speedway|sunoco|citgo|parking|parkmobile|toll|ezpass|e-zpass|amtrak|nj transit|metro|transit|gas station", "Transportation"),
    (r"kroger|walmart grocery|whole foods|trader joe|aldi|publix|meijer|costco|safeway|wegmans|stop & shop|shoprite|h-e-b|food lion|instacart|market", "Groceries"),
    (r"netflix|spotify|hulu|disney\+|youtube premium|apple\.com/bill|icloud|google storage|openai|chatgpt|anthropic|claude\.ai|adobe|microsoft 365|amazon prime", "Subscriptions"),
    (r"amazon|amzn|target|best buy|walmart|ebay|etsy|nike|apple store|home depot|lowe's|ikea|uniqlo|zara", "Shopping"),
    (r"steam|playstation|xbox|nintendo|amc |regal|cinema|ticketmaster|stubhub|bowling", "Entertainment"),
    (r"verizon|at&t|t-mobile|comcast|xfinity|spectrum|duke energy|electric|water bill|insurance|geico|progressive|state farm", "Bills & Utilities"),
    (r"cvs|walgreens|pharmacy|dental|medical|clinic|hospital|planet fitness|gym", "Health"),
    (r"airline|delta air|united air|american air|southwest|jetblue|spirit air|frontier|hotel|marriott|hilton|hyatt|airbnb|expedia|booking\.com", "Travel"),
    (r"purdue|tuition|bookstore|chegg|coursera|udemy", "Education"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), c) for p, c in KEYWORDS]

_NOISE = re.compile(
    r"^(tst\*|sq \*|sp \*|pp\*|paypal \*|dd \*|pos |debit card purchase |purchase )|"
    r"(\s+#?\d{3,}.*$)|(\s+[A-Z]{2}\s*$)",
    re.IGNORECASE,
)


def clean_merchant(description: str, counterparty: str | None = None) -> str:
    """Best-effort merchant name: prefer the bank's counterparty, else tidy the description."""
    if counterparty and counterparty.strip():
        return counterparty.strip().upper()[:60]
    name = description.strip()
    for _ in range(3):
        name = _NOISE.sub("", name).strip()
    name = re.sub(r"\s{2,}", " ", name)
    return (name or description.strip()).upper()[:60]


def auto_category(description: str, teller_category: str | None) -> str:
    # Keyword rules for transfers/payments win, so a card payment Teller calls "general" never counts as spending
    for pattern, category in _COMPILED[:2]:
        if pattern.search(description):
            return category
    mapped = TELLER_MAP.get((teller_category or "").lower())
    if mapped:
        return mapped
    for pattern, category in _COMPILED:
        if pattern.search(description):
            return category
    return "Other"


def effective_category(row) -> str:
    """The category shown in the app for a DB row (user > merchant rule > auto)."""
    return row["user_category"] or row["rule_category"] or row["auto_category"]
