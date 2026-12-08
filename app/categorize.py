"""Turn raw bank transactions into categories.

Priority (highest first):
  1. A category you set by hand on that transaction
  2. A merchant rule you created ("always put CHIPOTLE in Dining")
  3. Plaid's own category for the transaction (personal_finance_category)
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

# Plaid personal_finance_category: specific "detailed" values first, then the broad "primary" ones
PLAID_DETAILED = {
    "FOOD_AND_DRINK_GROCERIES": "Groceries",
    "GENERAL_SERVICES_EDUCATION": "Education",
    "GENERAL_SERVICES_INSURANCE": "Bills & Utilities",
    "GENERAL_SERVICES_AUTOMOTIVE": "Transportation",
    "GENERAL_MERCHANDISE_PHARMACIES_AND_SUPPLEMENTS": "Health",
    "ENTERTAINMENT_TV_AND_MOVIES": "Subscriptions",
    "ENTERTAINMENT_MUSIC_AND_AUDIO": "Subscriptions",
}
PLAID_PRIMARY = {
    "FOOD_AND_DRINK": "Dining",
    "TRANSPORTATION": "Transportation",
    "TRAVEL": "Travel",
    "GENERAL_MERCHANDISE": "Shopping",
    "HOME_IMPROVEMENT": "Shopping",
    "ENTERTAINMENT": "Entertainment",
    "RENT_AND_UTILITIES": "Bills & Utilities",
    "BANK_FEES": "Bills & Utilities",
    "GOVERNMENT_AND_NON_PROFIT": "Other",
    "MEDICAL": "Health",
    "PERSONAL_CARE": "Health",
    "INCOME": "Income",
    "TRANSFER_IN": "Transfers & Payments",
    "TRANSFER_OUT": "Transfers & Payments",
    "LOAN_PAYMENTS": "Transfers & Payments",
    "GENERAL_SERVICES": None,  # too broad; fall through to keywords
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


def auto_category(description: str, primary: str | None = None, detailed: str | None = None) -> str:
    # Keyword rules for transfers/payments win, so a card payment is never counted as spending
    for pattern, category in _COMPILED[:2]:
        if pattern.search(description):
            return category
    mapped = PLAID_DETAILED.get(detailed or "") or PLAID_PRIMARY.get(primary or "")
    if mapped:
        return mapped
    for pattern, category in _COMPILED:
        if pattern.search(description):
            return category
    return "Other"


def effective_category(row) -> str:
    """The category shown in the app for a DB row (user > merchant rule > auto)."""
    return row["user_category"] or row["rule_category"] or row["auto_category"]
