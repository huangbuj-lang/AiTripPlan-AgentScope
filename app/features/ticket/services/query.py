"""票务业务：查库 + 把结果拼成紧凑文字 / 结构化数据。"""
from .. import repository

_FIELD = {"train": ("train_number", "seat_type"), "flight": ("flight_number", "cabin_type"), "concert": ("artist", "ticket_type")}


def _fmt(kind, rows):
    """把查询结果拼成「编号 座位 时间 价格 余票」逐行文字；空结果给提示。"""
    if not rows:
        return "没查到符合条件的票（城市名/日期要精确，日期格式 YYYY-MM-DD）"
    num_col, seat_col = _FIELD[kind]
    lines = []
    for r in rows:
        dep = r.get("departure_time") or r.get("start_time") or ""
        arr = r.get("arrival_time") or ""
        t = dep[11:16] + ("→" + arr[11:16] if arr else "")
        dt = dep[:10]
        lines.append(f"{r.get(num_col,'')} {r.get(seat_col,'')} {dt} {t} ¥{r.get('price','')} 余{r.get('remaining_seats','')}")
    return f"共{len(rows)}条：\n" + "\n".join(lines)


def trains_text(dep, arr, date, seat_type=None):
    """火车票查询 → 文字（给 LLM/工具用）。"""
    return _fmt("train", repository.query_trains(dep, arr, date, seat_type))


def flights_text(dep, arr, date, cabin_type=None):
    """航班查询 → 文字。"""
    return _fmt("flight", repository.query_flights(dep, arr, date, cabin_type))


def concerts_text(city, date=None, artist=None):
    """演出票查询 → 文字。"""
    return _fmt("concert", repository.query_concerts(city, date, artist))


def search(kind, **kw):
    """结构化查询（给 HTTP 接口用）：kind=train|flight|concert。"""
    if kind == "train":
        return repository.query_trains(kw.get("dep"), kw.get("arr"), kw.get("date"), kw.get("seat_type"))
    if kind == "flight":
        return repository.query_flights(kw.get("dep"), kw.get("arr"), kw.get("date"), kw.get("cabin_type"))
    return repository.query_concerts(kw.get("city"), kw.get("date"), kw.get("artist"))
