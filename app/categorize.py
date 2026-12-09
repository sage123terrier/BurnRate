"""Pick a category key for a bank transaction.

Keys are stable ids ("dining", "groceries", ...) that map to your editable
categories through the category_keys table, so renaming or merging categories
never breaks auto-categorization.

Order: transfer/income keywords > Plaid detailed > Plaid primary > keywords > "other".
"""
import re

PLAID_DETAILED = {
    "FOOD_AND_DRINK_GROCERIES": "groceries",
    "GENERAL_SERVICES_EDUCATION": "education",
    "GENERAL_SERVICES_INSURANCE": "bills",
    "GENERAL_SERVICES_AUTOMOTIVE": "transport",
    "GENERAL_MERCHANDISE_PHARMACIES_AND_SUPPLEMENTS": "health",
    "ENTERTAINMENT_TV_AND_MOVIES": "subscriptions",
    "ENTERTAINMENT_MUSIC_AND_AUDIO": "subscriptions",
}
PLAID_PRIMARY = {
    "FOOD_AND_DRINK": "dining", "TRANSPORTATION": "transport", "TRAVEL": "travel",
    "GENERAL_MERCHANDISE": "shopping", "HOME_IMPROVEMENT": "shopping", "ENTERTAINMENT": "fun",
    "RENT_AND_UTILITIES": "bills", "BANK_FEES": "bills", "MEDICAL": "health", "PERSONAL_CARE": "health",
    "GOVERNMENT_AND_NON_PROFIT": "other", "INCOME": "income",
    "TRANSFER_IN": "transfer", "TRANSFER_OUT": "transfer", "LOAN_PAYMENTS": "transfer",
}
KEYWORDS = [
    (r"autopay|payment thank you|online payment|card payment|transfer|zelle|venmo|cash app|paypal inst xfer", "transfer"),
    (r"payroll|direct dep|salary|interest paid", "income"),
    (r"uber eats|doordash|grubhub|chipotle|mcdonald|starbucks|dunkin|chick-fil-a|panera|taco bell|wendy|subway|domino|pizza|cafe|coffee|restaurant|grill|sushi|burger|bbq|diner|bakery|bagel|tst\*", "dining"),
    (r"uber|lyft|shell|exxon|mobil|chevron|marathon|speedway|sunoco|citgo|parking|toll|ezpass|amtrak|transit|gas station", "transport"),
    (r"kroger|whole foods|trader joe|aldi|publix|meijer|costco|safeway|wegmans|shoprite|food lion|instacart|market", "groceries"),
    (r"netflix|spotify|hulu|disney\+|youtube premium|apple\.com/bill|icloud|google storage|openai|chatgpt|claude\.ai|adobe|microsoft 365|amazon prime", "subscriptions"),
    (r"amazon|amzn|target|best buy|walmart|ebay|etsy|nike|apple store|home depot|lowe's|ikea", "shopping"),
    (r"steam|playstation|xbox|nintendo|amc |regal|cinema|ticketmaster|stubhub|bowling", "fun"),
    (r"verizon|at&t|t-mobile|comcast|xfinity|spectrum|electric|water bill|insurance|geico|progressive|rent", "bills"),
    (r"cvs|walgreens|pharmacy|dental|medical|clinic|hospital|gym|fitness", "health"),
    (r"airline|delta air|united air|american air|southwest|jetblue|hotel|marriott|hilton|airbnb|expedia", "travel"),
    (r"purdue|tuition|bookstore|chegg|coursera|udemy", "education"),
]
_RX = [(re.compile(p, re.I), k) for p, k in KEYWORDS]
_NOISE = re.compile(r"^(tst\*|sq \*|sp \*|pp\*|paypal \*|dd \*|pos |debit card purchase |purchase )|(\s+#?\d{3,}.*$)|(\s+[A-Z]{2}\s*$)", re.I)
COFFEE = re.compile(r"starbucks|dunkin|coffee|cafe|espresso|peet", re.I)


def clean_merchant(description: str, merchant_name: str | None = None) -> str:
    if merchant_name and merchant_name.strip():
        return merchant_name.strip().upper()[:60]
    name = description.strip()
    for _ in range(3):
        name = _NOISE.sub("", name).strip()
    return (re.sub(r"\s{2,}", " ", name) or description.strip()).upper()[:60]


def auto_key(description: str, primary: str | None = None, detailed: str | None = None) -> str:
    return guess(description, primary, detailed)[0]


def guess(description: str, primary: str | None = None, detailed: str | None = None,
          confidence: str | None = None) -> tuple[str, bool]:
    """Returns (category key, unsure). Unsure = nothing really matched, or Plaid said its guess is weak."""
    for rx, key in _RX[:2]:
        if rx.search(description):
            return key, False
    key = PLAID_DETAILED.get(detailed or "") or PLAID_PRIMARY.get(primary or "")
    if key:
        return key, (confidence or "").upper() in ("LOW", "UNKNOWN")
    for rx, key in _RX[2:]:
        if rx.search(description):
            return key, False
    return "other", True
