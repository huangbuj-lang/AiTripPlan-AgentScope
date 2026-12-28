"""票务功能：HTTP 路由。"""
from fastapi import APIRouter, Query

from .schemas import TicketOut
from .services import query as ticket_query

router = APIRouter(tags=["ticket"])


@router.get("/api/ticket/{kind}", response_model=TicketOut)
def search_ticket(kind: str, dep: str = Query(""), arr: str = Query(""), date: str = Query(""),
                  city: str = Query(""), seat_type: str = Query(""), artist: str = Query("")):
    """查票：kind=train/flight/concert（concerts 用 city/date/artist，train/flight 用 dep/arr/date）。"""
    if kind == "train":
        items = ticket_query.search("train", dep=dep, arr=arr, date=date, seat_type=seat_type or None)
    elif kind == "flight":
        items = ticket_query.search("flight", dep=dep, arr=arr, date=date, cabin_type=seat_type or None)
    elif kind == "concert":
        items = ticket_query.search("concert", city=city, date=date or None, artist=artist or None)
    else:
        return TicketOut(type=kind, count=0, items=[])
    return TicketOut(type=kind, count=len(items), items=items)
