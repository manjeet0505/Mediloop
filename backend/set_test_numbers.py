import asyncio
from dotenv import load_dotenv
load_dotenv(override=True)

from sqlalchemy import update
from app.database.connection import AsyncSessionLocal
from app.database.models import Patient

async def main():
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(Patient)
            .where(Patient.full_name == "Test Patient")
            .values(family_phone="+919540932794", doctor_phone="+919540932794")
        )
        await db.commit()
        print("Updated Test Patient family and doctor to +919540932794")

asyncio.run(main())