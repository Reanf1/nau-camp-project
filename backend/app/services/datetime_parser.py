"""日期、钟点及引文中的数字按会议当地日历核对。"""
import re
from datetime import date, timedelta

CALENDAR_PART = r"(?:\d{1,2}|[一二两三四五六七八九十]{1,3})"
MONTH_DAY = re.compile(rf"(?<![年\d零〇一二两三四五六七八九十])(?:(\d{{4}})\s*年\s*)?"
                       rf"({CALENDAR_PART})\s*月\s*({CALENDAR_PART})\s*[日号]")
ABSOLUTE_DATE = re.compile(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}日?|" + re.sub(r"\((?!\?)", "(?:", MONTH_DAY.pattern))
COUNT = r"(?:[0-9]{1,7}|[零〇一二两三四五六七八九十百千]{1,12})"
DURATION = re.compile(rf"(?<![\d.-])({COUNT})\s*(天|周|(?:个\s*)?(?:星期|工作日))\s*(?:后|内)"
                      r"|(?<![a-z])in\s+([0-9]{1,7})\s+(days?|weeks?)\b", re.I)
DATE_EXPR = re.compile(ABSOLUTE_DATE.pattern + "|" + re.sub(r"\((?!\?)", "(?:", DURATION.pattern)
                       + r"|(?:下下|下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]|今天|明后天|明天|后天|尽快|近期|下周再看|稍后|时间待定|日期待定|day after tomorrow|tomorrow|today|(?:next |this )?(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)|asap|soon", re.I)
CLOCK = r"(?:(凌晨|早上|上午|中午|下午|傍晚|晚上)?([0-9零〇一二两三四五六七八九十]{1,3})[点时](半|[0-9零〇一二三四五六七八九十]{1,3}分)?|([0-9]{1,2}):([0-9]{2}))"
# 供分句器嵌入的表达式只匹配整段日期，不暴露钟点解析用的捕获组。
DUE_PHRASE = re.compile(r"(?:" + DATE_EXPR.pattern + r")(?:\s*" + re.sub(r"\((?!\?)", "(?:", CLOCK) + r")?(?:之?前)?", re.I)
VAGUE = re.compile(r"尽快|近期|再看|待定|稍后|明后天|asap|soon|tbd", re.I)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _exact_count(number):
    # “三五天”“一二日”等连写的数码可能是概数，不能直接按十进制拼接。
    if not number.isascii() and len(number) > 1 and not any(place in number for place in "十百千"):
        return None
    return chinese_number(number)


def _calendar_day(value, meeting_date):
    if md := MONTH_DAY.fullmatch(value):
        year = md[1] or (meeting_date and meeting_date.year)
        month, day = _exact_count(md[2]), _exact_count(md[3])
        if not year or not month or not day:
            return None
        value = f"{year}年{month}月{day}日"
    full = re.fullmatch(r"(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?", value)
    if full:
        try:
            return date(*map(int, full.groups()))
        except ValueError:
            return None
    if meeting_date is None:
        return None
    if duration := DURATION.fullmatch(value):
        count = _exact_count(duration[1] or duration[3])
        unit = duration[2] or duration[4]
        if count is None or "工作日" in unit:
            return None
        days = count if unit in ("天", "day", "days") else 7 * count
        return meeting_date + timedelta(days=days) if days <= (date.max - meeting_date).days else None
    relative = {"今天": 0, "today": 0, "明天": 1, "tomorrow": 1, "后天": 2, "day after tomorrow": 2}
    if value in relative:
        return meeting_date + timedelta(days=relative[value])
    zh = re.fullmatch(r"(下下|下|本|这)?(?:周|星期|礼拜)([一二三四五六日天])", value)
    en = re.fullmatch(r"(next |this )?(" + "|".join(DAYS) + ")", value)
    if not (zh or en):
        return None
    week = 2 if value.startswith("下下") else int(value.startswith(("下", "next")))
    weekday = "一二三四五六日".index(zh[2].replace("天", "日")) if zh else DAYS.index(en[2])
    offset = 7 * week + weekday - meeting_date.weekday()
    if not (zh or en)[1] and offset < 0:
        offset += 7
    return meeting_date + timedelta(days=offset)


def chinese_number(value):
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if value.isascii() and value.isdigit():
        return int(value)
    if "千" in value or "百" in value:
        # 有明确数位才换算；“一千二”之类省略单位的口语保留原话。
        match = re.fullmatch(r"(?:([一二三四五六七八九])千)?(?:零?([一二三四五六七八九])百)?"
                             r"(?:零?([一二三四五六七八九])十)?(?:零?([一二三四五六七八九]))?", value)
        if match and not re.search(r"[百千][一二三四五六七八九]$", value):
            return sum(digits.index(ch) * unit for ch, unit in zip(match.groups(), (1000, 100, 10, 1)) if ch)
        return None
    if "十" in value:
        tens, _, units = value.partition("十")
        if tens in ("", *digits) and units in ("", *digits):
            return 10 * (digits.index(tens) if tens else 1) + (digits.index(units) if units else 0)
    if value and all(c in digits for c in value):
        return int("".join(str(digits.index(c)) for c in value))
    return None


def deadline_values(raw, meeting_date):
    """返回日期和唯一展示文本；不能完整解析时保留用户或模型的原话。"""
    if not raw or VAGUE.search(raw):
        return None, raw
    value = raw.strip().lower().removesuffix("前").removesuffix("之").strip()
    clock = re.search(CLOCK + "$", value)
    day = _calendar_day(value[:clock.start()].strip() if clock else value, meeting_date)
    if not day or not clock:
        return day, day.isoformat() if day else raw
    parsed = clock_value(clock)
    return (day, f"{day.isoformat()} {parsed}") if parsed else (None, raw)


def clock_value(clock):
    """将匹配到的中文或数字钟点转换为 24 小时时刻。"""
    period, hour_text, minute_text, hour24, minute24 = clock.groups()
    hour = chinese_number(hour24 or hour_text)
    minute = 30 if minute_text == "半" else chinese_number(minute24 or (minute_text or "0").rstrip("分"))
    if hour is None or minute is None or hour > 23 or minute > 59 or (period and hour > 12):
        return None
    if period in ("下午", "傍晚", "晚上") and hour < 12 or period == "中午" and 1 <= hour <= 5:
        hour += 12
    if period == "凌晨" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}"


def resolve_date(raw, meeting_date: date | None):
    return deadline_values(raw, meeting_date)[0]


# 带显式数位的复合数词可以独立识别；孤立数字字形须结合量词，避免把普通词误读为数量。
DIGIT = r"[零〇一二两三四五六七八九]"
NUMERALS = r"[零〇一二两三四五六七八九十百千万]"
QUANTITIES = rf"(?:{DIGIT}+[十百千万]{NUMERALS}*|[十百千]{DIGIT}{NUMERALS}*|{NUMERALS}+(?=[人位种元份场点名台张天项月日年个]|(?:周|星期)[后内]|选项))"


def comparable(text, meeting_date=None):
    """统一数量和星期写法；会议年份只能作为日期的年份补全。"""
    def normalize_quantity(match):
        number = chinese_number(match[0])
        return str(number) if number is not None else match[0]

    # 省略量词的数词也需和候选陈述中的数值核对。
    bare_quantity = r"[零〇一二两三四五六七八九]*[十百千][零〇一二两三四五六七八九十百千]*(?=[，,。；;！!?？\s]|是|仅|为|$)"
    text = re.sub(QUANTITIES + "|" + bare_quantity, normalize_quantity, text)
    text = re.sub(r"[这本]周(?=[一二三四五六日天])", "周", text)
    if meeting_date:
        text = re.sub(fr"(?<!\d){meeting_date.year}年", "", text)
    return text


def has_deadline(raw, quote, meeting_date):
    # 日历值不随排版空格改变。
    def normalized(text):
        return "".join(comparable(text, meeting_date).casefold().split())

    value = normalized(raw)
    for match in DUE_PHRASE.finditer(quote):
        token = match[0]
        token_value = normalized(token)
        day = normalized(DATE_EXPR.match(token)[0])
        if value in (token_value, token_value.removesuffix("前").removesuffix("之"), day):
            # 裸星期与“本周”只有在实际指向同一天时方可互换。
            if deadline_values(raw, meeting_date)[0] == deadline_values(token, meeting_date)[0]:
                return True
    return not DUE_PHRASE.fullmatch(value) and value in normalized(quote)


def numbers_supported(claim, context):
    pattern = r"\d+(?:\.\d+)?|" + QUANTITIES
    month_day = r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]"
    return (set(re.findall(pattern, claim)) <= set(re.findall(pattern, context))
            and set(re.findall(month_day, claim)) <= set(re.findall(month_day, context)))


def conflicts_with_year(claim, context, meeting_date):
    if not meeting_date or f"{meeting_date.year}年" not in claim:
        return False
    explicit = re.findall(r"(?<!\d)(\d{4})年", context)
    return bool(explicit and str(meeting_date.year) not in explicit)


def checked_deadline(raw, status, quotes, meeting_date):
    """先核对所报原话，再计算日期和展示值。模糊表述保留原话。"""
    grounded, day, display = True, None, None
    if status == "unmentioned":
        raw = None
    elif raw and not any(has_deadline(raw, q, meeting_date) for q in quotes):
        grounded, raw, status = False, None, "tbd"
    elif status == "explicit":
        day, display = deadline_values(raw, meeting_date)
        if not day:
            status = "tbd"
    return grounded, dict(due_date=day, due_date_raw=raw, due_date_status=status, due_time_display=display or raw)
