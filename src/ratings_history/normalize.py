"""Make ratings from different agencies comparable without changing what was published."""
import re
from functools import lru_cache

_SP = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-",
       "B+", "B", "B-", "CCC+", "CCC", "CCC-", "CC", "C"]
_MOODYS = ["Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3", "Ba1", "Ba2", "Ba3",
           "B1", "B2", "B3", "Caa1", "Caa2", "Caa3", "Ca", "C"]
_DEFAULT = {"D": 22, "SD": 22, "RD": 22}
RANKS = {
    "moodys": {r: i for i, r in enumerate(_MOODYS, 1)},
    "sp": {r: i for i, r in enumerate(_SP, 1)} | _DEFAULT,
    "fitch": {r: i for i, r in enumerate(_SP, 1)} | _DEFAULT,
}
_WITHDRAWN = {"NR", "WR", "WD", "PIF", "NR/NR"}
_SHORT = {
    "moodys": re.compile(r"P-[123]|NP|V?MIG ?\d|S\.?G\.?"),
    "sp": re.compile(r"(A-[123][+]?|SP-[123][+]?)( ?\((HIGH|MID|LOW)\))?|P-[1-5] ?(\((High|Low)\))?|K-\d"),
    "fitch": re.compile(r"F[123][+]?(/F[123][+]?)?"),
}


@lru_cache(maxsize=None)
def clean_rating(raw, agency, subtype):
    """Return (cleaned rating, rank, scale). Rank 1 is AAA/Aaa, 21 is C, 22 is in default.

    Only ratings on the global long-term scale get a rank.
    """
    if not raw:
        return None, None, "unrecognised"
    r = raw.replace(" (sf)", "").replace("(sf)", "").strip()
    sub = subtype or ""
    prelim = "Preliminary" in sub
    for mark in ("prelim", "pre"):
        if agency != "moodys" and r.endswith(mark):
            r, prelim = r[: -len(mark)], True
    if agency == "moodys" and r.startswith("(P)"):
        r, prelim = r[3:], True
    if r in _WITHDRAWN:
        return None, None, "withdrawn"
    if "National Scale" in sub or "Regional Scale" in sub:
        return r, None, "national"
    if (agency == "moodys" and re.search(r"\.[a-z]{2}$|^MX-|^BO-", r)) or (
            agency == "sp" and re.match(r"[a-z]{2}(?=[A-Z])", r)):
        return r, None, "national"
    if _SHORT[agency].fullmatch(r):
        return r, None, "short_term"
    if agency == "sp" and "/" in r:  # long-term / short-term pair
        r = r.split("/")[0].strip()
    rank = RANKS[agency].get(r)
    if rank is None:
        special = (agency == "sp" and re.fullmatch(r"[ABCD]+[+-]?(p|pi)", r)) or "(xgs)" in r or "(dcr)" in r
        return r, None, "special" if special else "unrecognised"
    return (r, None, "preliminary") if prelim else (r, rank, "global")


@lru_cache(maxsize=None)
def enhancement(rating_type, subtype):
    """'enhanced' ratings lean on insurance or a guarantee; 'underlying' ones do not. None if not stated."""
    t = f"{rating_type or ''} {subtype or ''}".lower()
    if "underlying" in t or "unenhanced" in t:
        return "underlying"
    return "enhanced" if "enhanced" in t or "insured" in t else None


@lru_cache(maxsize=None)
def term(scale, rating_type, subtype, term_text):
    if scale == "short_term":
        return "short"
    if scale == "global":
        return "long"
    t = f"{rating_type or ''} {term_text or ''}".lower().replace("-", " ")
    short = "short" in t or "commercial paper" in t or t.startswith("st ") or (subtype or "").endswith(" ST")
    return "short" if short else "long"
