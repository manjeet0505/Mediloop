"""
Shared dose logic used by both the patient portal routes and the
background reminder scheduler. Single source of truth — no in-memory
state, everything reads/writes the real Postgres tables.
"""
from datetime import datetime, timedelta, timezone, date
import uuid
import os
import requests
from zoneinfo import ZoneInfo
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.database.models import Patient, DoseEvent, StockLevel

IST = ZoneInfo("Asia/Kolkata")

DOSE_TIMES_IST = {
    1: ["09:00"],
    2: ["09:00", "21:00"],
    3: ["08:00", "14:00", "20:00"],
    4: ["08:00", "13:00", "18:00", "22:00"],
}

def ist_today() -> date:
    return datetime.now(IST).date()

def ist_slot_utc(day: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=IST).astimezone(timezone.utc)

def ist_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(timezone.utc)
    return start, start + timedelta(days=1)

# ── Message templates (console stub for now — swap send_whatsapp_message's
#    body for the real Meta Business API call later, signature stays same) ──
MESSAGES = {
    "en": {
        "reminder": "💊 Medicine Reminder: Time to take {medicine} ({dosage}). Reply 1 to confirm.",
        "family_alert": "🚨 Family Alert: {patient} has missed {count} doses recently. Please check on them.",
        "doctor_alert": "🏥 Doctor Alert: Patient {patient} has missed {count} doses. Immediate attention needed.",
        "vital_critical": "🚨 Critical Vital Alert: {patient}'s {vital_label} reading is {value} — this is outside the safe range. Please seek medical attention.",
        "vital_critical_doctor": "🏥 Critical Vital Alert: Patient {patient} recorded a critical {vital_label} reading of {value}. Immediate review needed.",
        "trend_rising": "📈 Trend Alert: {patient}'s {vital_label} has been consistently rising over the last 5 readings. Please monitor closely and consult your doctor if it continues.",
         "weekly_report": "📄 Your weekly health report is ready: {link}",
          "appointment_reminder_1d": "🏥 Reminder: You have an appointment with {doctor} tomorrow at {time}. Please plan accordingly.",
    "appointment_reminder_2h": "🏥 Reminder: Your appointment with {doctor} is in 2 hours ({time}).",
    "pre_visit_brief_doctor": "📋 Pre-visit brief for {patient} (appointment at {time}):\n\n{brief}",
    },
    "hi": {
        "reminder": "💊 दवाई याद दिलाना: {medicine} ({dosage}) लेने का समय हो गया है। पुष्टि के लिए 1 दबाएं।",
        "family_alert": "🚨 परिवार अलर्ट: {patient} ने हाल ही में {count} बार दवाई नहीं ली। कृपया जांच करें।",
        "doctor_alert": "🏥 डॉक्टर अलर्ट: मरीज {patient} ने {count} बार दवाई नहीं ली। तत्काल ध्यान चाहिए।",
        "vital_critical": "🚨 गंभीर स्वास्थ्य अलर्ट: {patient} की {vital_label} रीडिंग {value} है — यह सुरक्षित सीमा से बाहर है। कृपया तुरंत डॉक्टर से संपर्क करें।",
        "vital_critical_doctor": "🏥 गंभीर स्वास्थ्य अलर्ट: मरीज {patient} की {vital_label} रीडिंग {value} गंभीर स्तर पर है। तुरंत ध्यान चाहिए।",
        "trend_rising": "📈 ट्रेंड अलर्ट: {patient} की {vital_label} पिछली 5 रीडिंग्स में लगातार बढ़ रही है। कृपया ध्यान रखें और ज़रूरत पड़ने पर डॉक्टर से संपर्क करें।",
        "weekly_report": "📄 आपकी साप्ताहिक स्वास्थ्य रिपोर्ट तैयार है: {link}",
        "appointment_reminder_1d": "🏥 याद दिलाना: कल {time} बजे {doctor} के साथ आपकी अपॉइंटमेंट है। कृपया समय पर पहुंचें।",
    "appointment_reminder_2h": "🏥 याद दिलाना: {doctor} के साथ आपकी अपॉइंटमेंट 2 घंटे में ({time}) है।",
    "pre_visit_brief_doctor": "📋 {patient} के लिए विज़िट-पूर्व सारांश (अपॉइंटमेंट {time} बजे):\n\n{brief}",
    }
}


WHATSAPP_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_PHONE_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_API_URL = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_ID}/messages"

def send_whatsapp_message(phone: str, message: str, template: str | None = None,
                          params: list[str] | None = None, lang: str = "en") -> bool:
    """
    Sends ONLY approved WhatsApp templates. No template means nothing is sent,
    so a wrong or generic message never reaches a patient, family member or doctor.
    """
    if not template:
        print(f"⛔ NOT SENT (no approved template) → {phone}: {message}")
        return False
    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_ID:
        print(f"⚠️  WhatsApp not configured — would have sent to {phone}")
        return False

    clean_phone = phone.replace("+", "").replace(" ", "").replace("-", "")
    template_obj = {"name": template, "language": {"code": lang}}
    if params:
        template_obj["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)} for p in params],
        }]
    payload = {"messaging_product": "whatsapp", "to": clean_phone,
               "type": "template", "template": template_obj}

    try:
        response = requests.post(
            WHATSAPP_API_URL,
            headers={"Authorization": f"Bearer {WHATSAPP_TOKEN}",
                     "Content-Type": "application/json"},
            json=payload, timeout=10,
        )
        if response.status_code == 200:
            print(f"📱 WHATSAPP SENT → {phone} ({template})")
            return True
        print(f"❌ WHATSAPP FAILED → {phone}: {response.status_code} {response.text}")
        return False
    except Exception as e:
        print(f"❌ WHATSAPP ERROR → {phone}: {e}")
        return False

async def ensure_todays_doses(patient: Patient, db: AsyncSession) -> list[DoseEvent]:
    """
    Creates missing IST slots for today for every medicine with stock left.
    Existing slots are untouched (unique index + ON CONFLICT DO NOTHING).
    """
    day = ist_today()
    day_start, day_end = ist_day_bounds_utc(day)

    stocks = (await db.execute(
        select(StockLevel).where(StockLevel.patient_id == patient.id)
    )).scalars().all()

    for s in stocks:
        if max(s.total_quantity - s.doses_taken, 0) <= 0:
            continue
        per_day = max(1, min(s.doses_per_day or 1, 4))
        for t in DOSE_TIMES_IST[per_day]:
            slot_utc = ist_slot_utc(day, t)
            if slot_utc < datetime.now(timezone.utc) - timedelta(hours=2):
                continue  # past slot: don't create fake 'missed' doses
            stmt = pg_insert(DoseEvent).values(
                id=str(uuid.uuid4()),
                patient_id=patient.id,
                medicine_name=s.medicine_name,
                dosage=s.dosage,
                scheduled_time=slot_utc,
                status="pending",
            ).on_conflict_do_nothing(
                index_elements=["patient_id", "medicine_name", "scheduled_time"]
            )
            await db.execute(stmt)
    await db.commit()

    result = await db.execute(
        select(DoseEvent).where(
            DoseEvent.patient_id == patient.id,
            DoseEvent.scheduled_time >= day_start,
            DoseEvent.scheduled_time < day_end,
        ).order_by(DoseEvent.scheduled_time)
    )
    return result.scalars().all()


async def generate_todays_doses_for_all(db: AsyncSession) -> int:
    """Called by the scheduler every day at 00:05 IST and once on startup."""
    patients = (await db.execute(
        select(Patient).where(Patient.is_active == True)
    )).scalars().all()
    for p in patients:
        await ensure_todays_doses(p, db)
    return len(patients)


async def send_due_reminders(db: AsyncSession) -> int:
    """
    Finds doses that are due right now and haven't been reminded yet,
    sends a WhatsApp reminder, and stamps reminder_sent_at so it never
    fires twice. Returns how many reminders were sent.
    """
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(minutes=10)  # don't spam very old backlog on first run

    result = await db.execute(
        select(DoseEvent).where(
            DoseEvent.status == "pending",
            DoseEvent.reminder_sent_at.is_(None),
            DoseEvent.scheduled_time <= now,
            DoseEvent.scheduled_time >= window_start,
        )
    )
    due_doses = result.scalars().all()
    if not due_doses:
        return 0

    sent = 0
    for dose in due_doses:
        result = await db.execute(select(Patient).where(Patient.id == dose.patient_id))
        patient = result.scalar_one_or_none()
        if not patient:
            continue

        lang = patient.language or "en"
        templates = MESSAGES.get(lang, MESSAGES["en"])
        msg = templates["reminder"].format(medicine=dose.medicine_name, dosage=dose.dosage or "")
        if lang == "hi":
            tpl, tpl_lang = "dose_reminder_hi", "hi"
        else:
            tpl, tpl_lang = "dose_reminder", "en"

        if send_whatsapp_message(
            patient.phone, msg,
            template=tpl,
            params=[dose.medicine_name, dose.dosage or "as prescribed"],
            lang=tpl_lang,
        ):
            dose.reminder_sent_at = now
            sent += 1

    await db.commit()
    return sent


LEVEL_RANK = {"normal": 0, "family": 1, "emergency": 2}


async def process_missed_doses_and_escalate(db: AsyncSession) -> int:
    """
    1. Marks doses overdue by 2+ hours as 'missed'.
    2. Recomputes escalation for EVERY active patient on every run (24h window).
    3. Alerts only on upward change, and only saves the new level AFTER the
       WhatsApp send succeeds. A failed alert stays pending and is retried next minute.
    """
    now = datetime.now(timezone.utc)
    overdue_cutoff = now - timedelta(hours=2)

    overdue = (await db.execute(
        select(DoseEvent).where(
            DoseEvent.status == "pending",
            DoseEvent.scheduled_time <= overdue_cutoff,
        )
    )).scalars().all()
    for dose in overdue:
        dose.status = "missed"
    if overdue:
        await db.commit()

    window_start = now - timedelta(hours=24)
    patients = (await db.execute(
        select(Patient).where(Patient.is_active == True)
    )).scalars().all()

    for patient in patients:
        missed_count = (await db.execute(
            select(func.count(DoseEvent.id)).where(
                DoseEvent.patient_id == patient.id,
                DoseEvent.status == "missed",
                DoseEvent.scheduled_time >= window_start,
            )
        )).scalar_one()

        if missed_count >= 7:
            new_level = "emergency"
        elif missed_count >= 3:
            new_level = "family"
        else:
            new_level = "normal"

        old_level = patient.escalation_level or "normal"
        if new_level == old_level:
            continue

        if LEVEL_RANK[new_level] > LEVEL_RANK[old_level]:
            lang = patient.language or "en"
            templates = MESSAGES.get(lang, MESSAGES["en"])

            if new_level == "emergency" and patient.doctor_phone:
                ok = send_whatsapp_message(
                    patient.doctor_phone,
                    templates["doctor_alert"].format(patient=patient.full_name, count=missed_count),
                    template="doctor_alert",
                    params=[patient.full_name, str(missed_count)],
                    lang="en",
                )
                if not ok:
                    continue  # keep old level, retry next run

            elif new_level == "family" and patient.family_phone:
                ok = send_whatsapp_message(
                    patient.family_phone,
                    templates["family_alert"].format(patient=patient.full_name, count=missed_count),
                    template="family_alert",
                    params=[patient.full_name, str(missed_count)],
                    lang="en",
                )
                if not ok:
                    continue  # keep old level, retry next run

            else:
                print(f"⚠️  {patient.full_name}: level {new_level} but no phone on file, no alert sent")

        patient.escalation_level = new_level
        patient.last_escalation_at = now

    await db.commit()
    return len(overdue)

VITAL_LABELS = {
    "bp": "Blood Pressure",
    "blood_sugar": "Blood Sugar",
    "weight": "Weight",
    "spo2": "SpO2",
    "heart_rate": "Heart Rate",
}


def send_vital_alert(patient: Patient, vital_type: str, value_1: float, value_2: float | None, unit: str) -> None:
    """
    Sends an immediate WhatsApp alert to the patient (and doctor, if on file)
    for a critical vital reading. Fire-and-forget — caller already saved the
    VitalReading row, this just notifies.
    """
    lang = patient.language or "en"
    templates = MESSAGES.get(lang, MESSAGES["en"])
    vital_label = VITAL_LABELS.get(vital_type, vital_type)

    if vital_type == "bp" and value_2 is not None:
        value_str = f"{value_1}/{value_2} {unit}"
    else:
        value_str = f"{value_1} {unit}"

    patient_msg = templates["vital_critical"].format(
        patient=patient.full_name, vital_label=vital_label, value=value_str
    )
    send_whatsapp_message(patient.phone, patient_msg)

    if patient.doctor_phone:
        doctor_msg = templates["vital_critical_doctor"].format(
            patient=patient.full_name, vital_label=vital_label, value=value_str
        )
        send_whatsapp_message(patient.doctor_phone, doctor_msg)