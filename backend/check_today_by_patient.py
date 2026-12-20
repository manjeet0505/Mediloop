import asyncio
from dotenv import load_dotenv
load_dotenv(override=True)

from sqlalchemy import select
from app.database.connection import AsyncSessionLocal
from app.database.models import DoseEvent, Patient
from app.services.dose_service import ist_today, ist_day_bounds_utc

async def main():
    start, end = ist_day_bounds_utc(ist_today())
    async with AsyncSessionLocal() as db:
        names = {p.id: p.full_name for p in (await db.execute(select(Patient))).scalars().all()}
        rows = (await db.execute(
            select(DoseEvent).where(DoseEvent.scheduled_time >= start, DoseEvent.scheduled_time < end)
            .order_by(DoseEvent.scheduled_time)
        )).scalars().all()
    for r in rows:
        print(f"{r.scheduled_time.strftime('%H:%M')} UTC | {names.get(r.patient_id, '?'):20} | {r.medicine_name:14} | {r.patient_id[:8]}")
    print(f"Total: {len(rows)}")

asyncio.run(main())