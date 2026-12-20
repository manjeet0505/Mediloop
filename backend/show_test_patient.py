import asyncio
from dotenv import load_dotenv
load_dotenv(override=True)

from sqlalchemy import select
from app.database.connection import AsyncSessionLocal
from app.database.models import Patient

async def main():
    async with AsyncSessionLocal() as db:
        p = (await db.execute(
            select(Patient).where(Patient.full_name == "Test Patient")
        )).scalar_one()
        print("PATIENT:", p.phone)
        print("FAMILY:", p.family_phone)
        print("DOCTOR:", p.doctor_phone)

asyncio.run(main())