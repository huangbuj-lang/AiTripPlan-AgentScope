"""出行服务功能：HTTP 路由。"""
from fastapi import APIRouter, Query

from . import repository
from .schemas import TripOut

router = APIRouter(tags=["trip"])


@router.get("/api/trip/car-rentals", response_model=TripOut)
def car_rentals(pickup: str = Query(...), return_city: str = Query(...), date: str = Query(...),
                car_type: str = Query("")):
    """查租车。"""
    items = repository.query_car_rentals(pickup, return_city, date, car_type or None)
    return TripOut(type="car_rental", count=len(items), items=items)


@router.get("/api/trip/insurances", response_model=TripOut)
def insurances(insurance_type: str = Query("")):
    """查旅行保险。"""
    items = repository.query_insurances(insurance_type or None)
    return TripOut(type="insurance", count=len(items), items=items)
