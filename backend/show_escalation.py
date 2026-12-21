import asyncio
from dotenv import load_dotenv
load_dotenv(override=True)

from sqlalchemy import select, func
from app.database.connection import AsyncSessionLocal
from app.database.models import Patient, DoseEvent

async def main():
    async with AsyncSessionLocal() as db:
        p = (await db.execute(
            select(Patient).where(Patient.full_name == "Test Patient")
        )).scalar_one()
        missed = (await db.execute(
            select(func.count(DoseEvent.id)).where(
                DoseEvent.patient_id == p.id,
                DoseEvent.status == "missed",
            )
        )).scalar_one()
        print("LEVEL:", p.escalation_level)
        print("MISSED (total):", missed)
        print("LAST ESCALATION:", p.last_escalation_at)

asyncio.run(main())