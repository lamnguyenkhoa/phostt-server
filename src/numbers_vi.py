"""Vietnamese spoken numbers to digits: "năm chục tỷ" -> "50 tỷ".

Rules only, and cautious: words like "năm" (five/year), "một" (one/a) and "không"
(zero/not) are left alone unless the words around them make the number clear.
Input is lowercase text without punctuation, as the speech model writes it.
"""
UNITS = {"không": 0, "một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6,
         "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9}
# Last digit after "mười"/"mươi". No "năm": 15 is "mười lăm", "mười năm" is ten years.
LAST = {"một": 1, "mốt": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "lăm": 5, "nhăm": 5,
        "sáu": 6, "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9}
SCALES = {"nghìn": 10**3, "ngàn": 10**3, "triệu": 10**6, "tỷ": 10**9, "tỉ": 10**9}
CUE_BEFORE = {"ngày", "mùng", "mồng", "tháng", "số", "quận"}
CUE_AFTER = {"giờ", "phút", "giây", "tuổi"}
# After "năm mười": "five to ten" of these. Not "tuổi": "năm mười tuổi" = the year I was 10.
RANGE_OF = {"năm", "tháng", "tuần", "ngày", "phút", "giây", "người", "lần", "cái", "đồng", "đô",
            "nghìn", "ngàn", "triệu", "tỷ", "tỉ"}
YEAR_WORDS = {"nay", "ngoái", "sau", "trước", "tới", "qua"}  # "năm nay" = this year


def _at(w, i):
    return w[i] if 0 <= i < len(w) else ""


def _tens(w, i):
    """10-99 starting at w[i], as (value, next index), or None."""
    a, b, c = _at(w, i), _at(w, i + 1), _at(w, i + 2)
    if a == "mười":
        return (10 + LAST[b], i + 2) if b in LAST and b not in ("mốt", "tư") else (10, i + 1)
    if UNITS.get(a, 0) == 0:
        return None
    if b == "chục":
        return UNITS[a] * 10, i + 2
    if b == "mươi":
        return (UNITS[a] * 10 + LAST[c], i + 3) if c in LAST else (UNITS[a] * 10, i + 2)
    # Short forms: "năm mốt" = 51. "tư" only before a cue ("ba tư" is also Persia).
    if UNITS[a] > 1 and (b in ("mốt", "lăm", "nhăm") or b == "tư" and _cue_after(w, i + 2)):
        return UNITS[a] * 10 + LAST[b], i + 2
    return None


def _below_1000(w, i):
    if _at(w, i) in UNITS and _at(w, i + 1) == "trăm":
        value, i = UNITS[w[i]] * 100, i + 2
        if _at(w, i) in ("linh", "lẻ") and _at(w, i + 1) in {**UNITS, "tư": 4}:
            return value + {**UNITS, "tư": 4}[w[i + 1]], i + 2
        rest = _tens(w, i)
        return (value + rest[0], rest[1]) if rest else (value, i)
    return _tens(w, i) or ((UNITS[w[i]], i + 1) if _at(w, i) in UNITS else None)


def _digit_pair(w, i):
    """"hai hai" -> 22 when exactly two number words stand together, else None."""
    if _at(w, i) in UNITS and _at(w, i + 1) in UNITS and _at(w, i + 2) not in {
            *UNITS, "mươi", "trăm", "chục", *SCALES}:
        return UNITS[w[i]] * 10 + UNITS[w[i + 1]]
    return None


def _short_year(w, i):
    """2000-2099 said without all its words: "hai nghìn hai hai" or, after "năm",
    "hai không hai hai" / "hai không mười một". (value, next index) or None."""
    if w[i:i + 2] not in (["hai", "nghìn"], ["hai", "ngàn"]) and not (
            w[i:i + 2] == ["hai", "không"] and _at(w, i - 1) == "năm"):
        return None
    if _digit_pair(w, i + 2):
        return 2000 + _digit_pair(w, i + 2), i + 4
    tens = _tens(w, i + 2) if w[i + 1] == "không" else None
    return (2000 + tens[0], tens[1]) if tens else None


def _number(w, i):
    """The number starting at w[i]: (value or None if unclear, next index), or None."""
    year = _short_year(w, i)
    if year:
        return year
    total, j, last = 0, i, None
    while True:
        if last == 1000 and _at(w, j) in UNITS and _at(w, j + 1) == "trăm":
            pair = _digit_pair(w, j + 2)                    # một nghìn chín trăm sáu bảy = 1967
            if pair is not None:
                return total + UNITS[w[j]] * 100 + pair, j + 4
        group = _below_1000(w, j)
        if last == 1000 and _at(w, j) in ("linh", "lẻ") and _at(w, j + 1) in UNITS:
            return total + UNITS[w[j + 1]], j + 2           # hai nghìn linh năm = 2005
        if not group:
            break
        value, k = group
        scale = SCALES.get(_at(w, k))
        if scale == 1000 and SCALES.get(_at(w, k + 1)) == 10**9:
            scale, k = 10**12, k + 1                        # nghìn tỷ
        if scale and (last is None or scale < last):
            total, j, last = total + value * scale, k + 1, scale
            continue
        if last is None:
            return value, k
        if last == 1000 and (value >= 10 or _at(w, j + 1) == "trăm"):
            return total + value, k
        if value and k == j + 1:
            return None, k                                  # "một triệu hai" = 1,2 triệu?
        break
    if last is None:
        return None
    return (None, j + 1) if _at(w, j) == "rưỡi" else (total, j)


def _format(n):
    for scale, name in ((10**12, "nghìn tỷ"), (10**9, "tỷ"), (10**6, "triệu")):
        if n >= scale and n % (scale // 10) == 0:
            whole, tenth = divmod(n // (scale // 10), 10)
            return f"{whole}{f',{tenth}' if tenth else ''} {name}"
    return f"{n:,}".replace(",", ".") if n >= 10000 else str(n)


def _cue_after(w, i):
    return _at(w, i) in CUE_AFTER or w[i:i + 2] == ["phần", "trăm"]


def _single_is_number(w, i):
    """Is the lone number word w[i] ("năm", "ba", ...) really a number here?"""
    word, prev, nxt = w[i], _at(w, i - 1), _at(w, i + 1)
    if word == "năm" and nxt in YEAR_WORDS:
        return False
    if _cue_after(w, i + 1):
        return word != "không" or nxt in ("giờ", "phần")
    if prev not in CUE_BEFORE or word == "không" or nxt == "lần":
        return False
    if nxt in UNITS and nxt != "năm":  # "số ba tám": digits read out, too unclear
        return False
    # "ngày một tăng" = increasingly; "số năm" = number of years.
    return (prev, word) not in {("ngày", "một"), ("số", "năm")}


def _decimals(w, i):
    """Digits after "phẩy": "hai mươi ba" -> "23", "không năm" -> "05"."""
    j = i
    while _at(w, j) in UNITS:
        j += 1
    if j - i >= 2 and _at(w, j) not in ("mươi", "trăm"):
        return "".join(str(UNITS[x]) for x in w[i:j]), j
    group = _below_1000(w, i)
    return (str(group[0]), group[1]) if group else None


def to_digits(text: str) -> str:
    w, out, i = text.split(), [], 0
    while i < len(w):
        j = i
        while _at(w, j) in UNITS:
            j += 1
        year_next = w[i] == "năm" and _short_year(w, i + 1)  # năm hai không hai hai
        if j - i >= 5 and not year_next and _at(w, j) not in {"mươi", "trăm", "chục", *SCALES}:
            out.append("".join(str(UNITS[x]) for x in w[i:j]))  # phone number, code
            i = j
            continue
        if _at(w, i) == "tư" and _at(w, i - 1) == "tháng":
            out.append("4")
            i += 1
            continue
        if w[i:i + 2] == ["năm", "mười"] and _at(w, i + 2) in RANGE_OF and _at(w, i - 1) != "tháng":
            out += ["5", "10"]  # "năm mười năm" = 5 to 10 years, not "năm 10 năm"
            i += 2
            continue
        found = _number(w, i)
        if not found:
            out.append(w[i])
            i += 1
            continue
        value, j = found
        decimals = _decimals(w, j + 1) if _at(w, j) == "phẩy" else None
        lone = j - i == 1 and w[i] in UNITS
        if value is None or lone and not decimals and not _single_is_number(w, i):
            out += w[i:j]
            i = j
            continue
        shown = _format(value)
        if decimals:
            shown, j = f"{value},{decimals[0]}", decimals[1]
        if w[j:j + 2] == ["phần", "trăm"]:
            shown, j = shown + "%", j + 2
        out.append(shown)
        i = j
    return " ".join(out)
