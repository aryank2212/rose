"""Spam and scam guard: a message that looks like phishing, a fake giveaway or a "send me the OTP" trick is called
out when ROSE tells him about it, and never gets an automatic reply. Pure pattern checks on this PC: nothing is
sent anywhere to be checked, and nothing is blocked; he decides.
"""
import re

SHORT = re.compile(r"https?://(?:bit\.ly|tinyurl\.com|t\.co|goo\.gl|cutt\.ly|rb\.gy|is\.gd|shorturl\.at|tiny\.cc|"
                   r"rebrand\.ly|ow\.ly|s\.id|t\.ly|wa\.link|linktr\.ee)/\S+", re.I)
LINK = re.compile(r"https?://([^/\s]+)", re.I)
BRANDS = ("paytm", "phonepe", "gpay", "googlepay", "sbi", "hdfc", "icici", "axis", "kotak", "amazon", "flipkart", "instagram",
          "whatsapp", "facebook", "google", "apple", "netflix", "jio", "airtel", "uidai", "aadhaar", "incometax", "npci")
REAL = re.compile(r"(?:^|\.)(?:paytm\.com|phonepe\.com|pay\.google\.com|google\.com|onlinesbi\.sbi|sbi\.co\.in|hdfcbank\.com|"
                  r"icicibank\.com|axisbank\.com|kotak\.com|amazon\.in|amazon\.com|flipkart\.com|instagram\.com|"
                  r"whatsapp\.com|facebook\.com|apple\.com|netflix\.com|jio\.com|airtel\.in|uidai\.gov\.in|"
                  r"incometax\.gov\.in|npci\.org\.in)$", re.I)
PATTERNS = [
    ("asks for a code", r"\b(share|send|tell|forward|bhej\w*|batao|bata do)\b.{0,30}\b(otp|code|pin|cvv|password)\b|"
                        r"\b(otp|code)\b.{0,20}\b(share|send|bhej\w*|batao)\b"),
    ("a prize or giveaway", r"\b(you(?:'ve| have)? won|congratulations?.{0,30}(won|selected|winner)|lucky (?:draw|winner)|"
                            r"lottery|jackpot|free (?:iphone|gift|recharge|reels? followers|followers)|claim (?:your|the) "
                            r"(?:prize|reward|gift)|giveaway winner)\b"),
    ("an urgent account threat", r"\b(account|kyc|pan|aadhaar|sim|card)\b.{0,40}\b(block\w*|suspend\w*|deactivat\w*|expire\w*|"
                                 r"close\w*|band ho)\b|\bupdate (?:your )?kyc\b|\bverify (?:your )?account (?:now|immediately|today)\b"),
    ("an easy-money offer", r"\b(earn|kamao)\b.{0,30}\b(daily|per day|from home|rs\.?|₹|\d+k)\b|\b(part.?time job|task job|"
                            r"like (?:and|&) earn|youtube like job|investment (?:doubl|plan)|double your money|crypto (?:signal|profit))\b"),
    ("a payment request from a stranger", r"\b(pay|send|transfer)\b.{0,20}(₹|rs\.?|inr)\s?\d+.{0,40}\b(fee|charges?|unlock|release|"
                                          r"refund|processing)\b"),
]
RX = [(why, re.compile(p, re.I)) for why, p in PATTERNS]


def _bad_link(text: str) -> str:
    if SHORT.search(text):
        return "a shortened link that hides where it goes"
    for host in LINK.findall(text):
        h = host.lower().split(":")[0]
        if REAL.search(h):
            continue
        name = re.sub(r"[^a-z]", "", h)
        if any(b in name for b in BRANDS):
            return f"a link pretending to be {next(b for b in BRANDS if b in name)} ({h})"
        if re.search(r"\.(xyz|top|click|buzz|rest|cfd|sbs|icu|monster|quest|zip|mov|loan|work)$", h) or re.fullmatch(r"[\d.]+", h):
            return f"a link to an odd address ({h})"
    return ""


def check(text: str) -> str:
    """Why this message looks like a scam, or "" if it doesn't."""
    t = text or ""
    reasons = [why for why, rx in RX if rx.search(t)]
    link = _bad_link(t)
    if link:
        reasons.append(link)
    if not reasons:
        return ""
    if reasons == ["asks for a code"] and not link and re.search(r"\b(is your|is the) (otp|code)\b|\bdo not share\b", t, re.I):
        return ""                                     # a real OTP message telling him not to share it
    return "; ".join(dict.fromkeys(reasons))
