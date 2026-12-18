"""The notification engine. Modules call emit(event, case, context, ref); approved templates decide what is sent, on which
channel, to whom and when. Consent and opt-outs come from the customer profile. Messages carry no links to confidential
documents (templates are checked): customers are pointed to the portal instead.

Delivery: dispatch() runs every 2 minutes. Email goes through the SMTP settings; SMS and WhatsApp wait for providers.
A message for a channel that isn't set up is HELD (not lost) and goes out once it is. Failures retry 3 times (5 min,
30 min, 2 h), then stop with the reason.
"""

import asyncio
import mimetypes
import re
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.models.comms import CommMessage, CommTemplate
from app.models.postsales import CustomerProfile, PostSalesCase

BASE = ["customer", "project", "unit", "case_code", "company"]
INTEREST_UPDATE_EMAIL = (
    "Dear {customer},\n\nThe payment against demand letter {demand_no} for the {stage} stage of unit {unit} at "
    "{project} is past its due date. Interest on delayed payment of Rs {interest} (including GST on the interest) "
    "is due as on {as_of}, as per the agreement.\n\nThe updated demand letter is attached. Please pay the "
    "outstanding amount with the interest at the earliest.\n\nIf you have already paid, please ignore this "
    "message and share the payment details with your relationship executive.\n\nRef {case_code}.\n{company}"
)


EVENTS: dict[str, dict] = {
    "onboarding_pending": {
        "label": "Onboarding pending (KYC and details needed)",
        "fields": [],
        "channels": ["email", "sms"],
        "subject": "Welcome to {project}: next steps for unit {unit}",
        "email": "Dear {customer},\n\nThank you for booking unit {unit} at {project}. Our customer relations team will help you complete your onboarding: we need your KYC documents and contact details.\n\nYour reference: {case_code}.\n\nRegards,\n{company}",
        "sms": "Dear {customer}, welcome to {project} (unit {unit}). Our team will contact you to complete KYC. Ref {case_code}. -{company}",
    },
    "booking_welcome": {
        "label": "Welcome & confirmation of booking details (sent when a flat is booked)",
        "fields": [
            "date",
            "tower",
            "floor",
            "configuration",
            "carpet_area",
            "parking",
            "channel_partner",
            "basic_price",
            "other_charges",
            "gst",
            "agreement_value",
            "additional_charges",
            "booking_amount",
            "balance",
            "payment_plan",
            "possession_timeline",
            "specifications",
            "parking_allocation",
            "maintenance",
            "commitments",
            "other_terms",
            "crm_name",
            "crm_designation",
            "crm_mobile",
        ],
        "channels": ["email"],
        "transactional": True,  # to the email given at booking, before onboarding consent is recorded
        "subject": "Welcome to {project} – Confirmation of Flat Details & Commercial Terms",
        "email": 'Date: {date}\n\nDear {customer},\n\nGreetings from {company}!\n\nCongratulations on your new home!\n\nIt gives us immense pleasure to welcome you to the {project} family. We sincerely thank you for placing your trust in us and choosing our project for this important milestone in your life.\n\nAs part of our commitment to transparency and a positive customer experience, we would like to formally share below the key details of your booking, including the flat configuration, commercial aspects and important terms and conditions as discussed and communicated during the sales process.\n\n1. Property & Booking Details\nProject Name: {project}\nFlat/Unit Number: {unit}\nBuilding/Tower: {tower}\nFloor: {floor}\nFlat Configuration: {configuration}\nCarpet Area: {carpet_area}\nParking Details: {parking}\nChannel Partner: {channel_partner}\n\n2. Commercial Details\nBasic Sale Price: {basic_price}\nOther Applicable Charges: {other_charges}\nTaxes/GST (if applicable): {gst}\nTotal Agreement Value (excluding GST): {agreement_value}\nAdditional Charges, if any: {additional_charges}\nBooking Amount Paid: {booking_amount}\nBalance Payment (including GST and additional charges): {balance}\n\n3. Key Terms, Conditions & Commitments\nThe following key terms and details were communicated and discussed with you at the time of booking:\nPayment Plan: {payment_plan}\nPossession Timeline: {possession_timeline}\nSpecifications & Amenities: {specifications}\nParking Allocation/Entitlement: {parking_allocation}\nMaintenance & Other Charges: {maintenance}\nAdditional Commitments, if any: {commitments}\nOther Important Terms & Conditions: {other_terms}\n\n4. Client Acknowledgement & Confirmation\nWe request you to kindly review the above details and confirm that the information pertaining to your flat, project, commercial terms, specifications, amenities and key commitments accurately reflects what was communicated and understood during the sales discussions.\n\nIn case of any discrepancy, clarification or additional commitment discussed during the sales process that is not reflected above, we request you to kindly bring it to our attention so that the same can be reviewed and appropriately addressed.\n\nClient Confirmation:\nPlease reply to this email with the following confirmation: "I/We have reviewed the above-mentioned details and confirm that they accurately reflect my/our understanding of the key property details, commercial terms and commitments communicated during the booking process, subject to the executed Agreement for Sale and applicable project documents."\n\nOnce again, we thank you for choosing {company} and assure you of our continued support throughout your journey with us.\n\nOur relationship goes beyond the purchase of your home. Our CRM team will remain your dedicated point of contact for communication, updates, assistance and resolution of queries during your association with the project.\n\nWe look forward to making your home-buying journey a smooth, transparent and memorable experience.\n\nWarm Regards,\n{crm_name}\n{crm_designation}\n{project}\nMobile: {crm_mobile}\n{company}',
    },
    "crm_introduction": {
        "label": "Introduction from the customer's CRM (sent when a CRM is assigned)",
        "fields": ["date", "crm_name", "crm_designation", "crm_mobile", "crm_email"],
        "channels": ["email"],
        "transactional": True,
        "subject": "Welcome & Introduction – Your Dedicated CRM Manager",
        "email": "Date: {date}\n\nDear {customer},\n\nGreetings from {company}!\n\nIt gives me great pleasure to welcome you and introduce myself as your dedicated Customer Relationship Manager (CRM) for {project}.\n\nMy name is {crm_name}, and I will be your primary point of contact for all client-related communication and coordination throughout the project. I will be responsible for ensuring seamless communication, addressing your queries and concerns, facilitating timely updates, and providing you with a smooth and positive client experience.\n\nI strongly believe that effective communication, transparency and prompt resolution of concerns are essential to building a strong and lasting relationship. I assure you of my commitment to providing the necessary support and assistance and ensuring that your association with us is pleasant and hassle-free.\n\nShould you have any queries, require assistance or wish to share any feedback, please feel free to contact me directly. I will be happy to assist you.\n\nI look forward to establishing a long-term association with you and making your experience with us a rewarding one.\n\nWarm Regards,\n{crm_name}\n{crm_designation}\n{project}\nMobile: {crm_mobile}\nEmail: {crm_email}\n{company}",
    },
    "onboarding_link": {
        "label": "Onboarding link (verify, review details, upload KYC)",
        "fields": ["onboarding_link", "valid_until"],
        "channels": ["email"],
        "transactional": True,  # onboarding is where consent is collected
        "subject": "{project} unit {unit}: complete your onboarding",
        "email": "Dear {customer},\n\nThank you for booking unit {unit} at {project}. Please complete your onboarding using your private link:\n\n{onboarding_link}\n\nYou will be asked for a one-time code sent to this email address. You can then check the details we have, upload your KYC documents (PAN, identity and address proof, photograph) and give your consents. The link is valid until {valid_until}; please don't share it.\n\nRef {case_code}.\n{company}",
    },
    "kyc_clarification": {
        "label": "KYC clarification required",
        "fields": ["document", "reason"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: we need a clarification on your {document}",
        "email": "Dear {customer},\n\nWe could not accept your {document}: {reason}\n\nPlease share a corrected copy with your relationship executive.\n\nRef {case_code}.\n{company}",
    },
    "agreement_draft_ready": {
        "label": "Agreement draft ready for review",
        "fields": ["agreement_no"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: your agreement draft is ready",
        "email": "Dear {customer},\n\nThe draft agreement {agreement_no} for unit {unit} is ready for your review. Your relationship executive will share it with you securely.\n\nRef {case_code}.\n{company}",
    },
    "agreement_registered": {
        "label": "Agreement registered",
        "fields": ["registration_no", "registered_on"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: agreement registered",
        "email": "Dear {customer},\n\nYour agreement for unit {unit} was registered on {registered_on} (registration no. {registration_no}).\n\nRef {case_code}.\n{company}",
    },
    "demand_issued": {
        "label": "Demand issued",
        "fields": ["stage", "amount", "due_date", "interest_note"],
        "channels": ["email", "sms"],
        "mandatory": True,
        "subject": "{project} unit {unit}: payment demand for {stage}",
        "email": "Dear {customer},\n\nA payment of Rs {amount} for the {stage} stage of unit {unit} is due by {due_date}.{interest_note} The architect's certificate for the completed work is attached. Your demand letter will be shared with you securely by your relationship executive.\n\nRef {case_code}.\n{company}",
        "sms": "Dear {customer}, payment of Rs {amount} for {stage} (unit {unit}, {project}) is due by {due_date}. Ref {case_code}. -{company}",
    },
    "demand_cancelled": {
        "label": "Demand cancelled (sent automatically)",
        "fields": ["demand_no", "demand_date", "stage", "reason", "replacement_note"],
        "channels": ["email"],
        "mandatory": True,
        "transactional": True,
        "subject": "{project} unit {unit}: demand {demand_no} cancelled",
        "email": "Dear {customer},\n\nPlease note that demand letter {demand_no} dated {demand_date} for the {stage} stage of unit {unit} at {project} has been cancelled.\n\nReason: {reason}\n{replacement_note}\n\nIf you have any questions, please contact your relationship executive.\n\nRef {case_code}.\n{company}",
    },
    "demand_interest_update": {
        "label": "Demand letter updated with interest (sent by staff)",
        "fields": ["demand_no", "stage", "as_of", "interest"],
        "channels": ["email"],
        "mandatory": True,
        "transactional": True,
        "subject": "{project} unit {unit}: demand {demand_no} with interest on delayed payment",
        "email": INTEREST_UPDATE_EMAIL,
    },
    "demand_follow_up": {
        "label": "Demand follow-up (sent by staff)",
        "fields": [
            "stage",
            "amount",
            "demand_date",
            "today",
            "days_passed",
            "days_status",
            "due_date",
        ],
        "channels": ["email"],
        "subject": "Reminder: payment for {stage}, unit {unit}",
        "email": "Dear {customer},\n\nThis is a reminder about the payment demand for the {stage} stage of unit {unit} at {project}.\n\nDemand date: {demand_date}\nToday: {today}\nDays since the demand: {days_passed}\nDue date: {due_date} ({days_status})\nAmount due: Rs {amount}\n\nPlease ignore this if you have already paid, and share the payment reference with your relationship executive.\n\nRef {case_code}.\n{company}",
    },
    "agreement_draft_sent": {
        "label": "Agreement sent (PDF attached)",
        "fields": [],
        "channels": ["email"],
        "subject": "{project} unit {unit}: agreement for your review",
        "email": "Dear {customer},\n\nPlease find attached the agreement for unit {unit} at {project} for your review. Please share any comments or corrections with your relationship executive.\n\nRef {case_code}.\n{company}",
    },
    "receipt_sent": {
        "label": "Payment receipt sent (PDF attached)",
        "fields": ["receipt_no", "amount", "received_on"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: payment receipt {receipt_no}",
        "email": "Dear {customer},\n\nThank you for your payment of {amount} received on {received_on}. Please find attached receipt {receipt_no} for unit {unit} at {project}.\n\nRef {case_code}.\n{company}",
    },
    "document_shared": {
        "label": "Document sent to the customer (attached)",
        "fields": ["document"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: {document}",
        "email": "Dear {customer},\n\nPlease find attached {document} for unit {unit} at {project}. Please contact your relationship executive if you have any questions.\n\nRef {case_code}.\n{company}",
    },
    "document_to_bank": {
        "label": "Document sent to the customer's bank (attached)",
        "fields": ["document", "lender", "rm_name"],
        "channels": ["email"],
        "subject": "{customer}, unit {unit} at {project}: {document}",
        "email": "Dear {rm_name},\n\nPlease find attached {document} for our customer {customer}, unit {unit} at {project}, for the home loan with {lender}.\n\nRef {case_code}.\n{company}",
    },
    "payment_due_soon": {
        "label": "Payment approaching its due date",
        "fields": ["stage", "amount", "due_date"],
        "channels": ["email", "sms"],
        "subject": "Reminder: payment for {stage} due on {due_date}",
        "email": "Dear {customer},\n\nA reminder that Rs {amount} for the {stage} stage of unit {unit} is due on {due_date}. Please ignore this if you have already paid.\n\nRef {case_code}.\n{company}",
        "sms": "Reminder: Rs {amount} for {stage} (unit {unit}) due on {due_date}. Ignore if paid. Ref {case_code}. -{company}",
    },
    "payment_received": {
        "label": "Payment received (receipt issued)",
        "fields": ["amount", "receipt_no", "received_on"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: payment received, receipt {receipt_no}",
        "email": "Dear {customer},\n\nWe have received Rs {amount} on {received_on} towards unit {unit}. Receipt {receipt_no} has been issued.\n\nRef {case_code}.\n{company}",
    },
    "document_released": {
        "label": "New document available",
        "fields": ["document"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: a new document is available",
        "email": "Dear {customer},\n\nA new document, {document}, has been added to your file. Your relationship executive will share it with you securely.\n\nRef {case_code}.\n{company}",
    },
    "complaint_created": {
        "label": "Complaint or request registered",
        "fields": ["ticket_no", "title"],
        "channels": ["email"],
        "subject": "Your request {ticket_no} has been registered",
        "email": "Dear {customer},\n\nWe have registered your request {ticket_no}: {title}. We will keep you updated.\n\nRef {case_code}.\n{company}",
    },
    "possession_appointment": {
        "label": "Possession appointment confirmed",
        "fields": ["when", "location"],
        "channels": ["email", "sms"],
        "subject": "{project} unit {unit}: possession appointment confirmed",
        "email": "Dear {customer},\n\nYour possession appointment for unit {unit} is confirmed for {when} at {location}. Please bring your identity proof.\n\nRef {case_code}.\n{company}",
        "sms": "Possession of unit {unit} ({project}) confirmed for {when} at {location}. Bring ID proof. Ref {case_code}. -{company}",
    },
    "defect_rectified": {
        "label": "Defect rectified (please confirm)",
        "fields": ["defect_no", "description"],
        "channels": ["email"],
        "subject": "{defect_no}: the repair is complete",
        "email": "Dear {customer},\n\nThe repair for {defect_no} ({description}) is complete and has passed our quality check. Please let us know if you are satisfied.\n\nRef {case_code}.\n{company}",
    },
    "feedback_request": {
        "label": "Feedback request (after agreement, complaint closure, inspection, possession)",
        "fields": ["about"],
        "channels": ["email", "sms"],
        "subject": "{project} unit {unit}: how did we do?",
        "email": "Dear {customer},\n\nThank you for completing your {about} with us. We would value a minute of your time: please rate your experience and tell us anything that is still not right in the customer portal, under My Feedback.\n\nEvery response is read by your CRM team.\n\nRef {case_code}.\n{company}",
        "sms": "{company}: thank you for your {about} ({project} unit {unit}). Please rate us under My Feedback in the customer portal. Ref {case_code}.",
    },
    "refund_processed": {
        "label": "Refund processed",
        "fields": ["amount", "paid_on", "utr"],
        "channels": ["email"],
        "subject": "{project} unit {unit}: refund processed",
        "email": "Dear {customer},\n\nYour refund of Rs {amount} was paid on {paid_on} (reference {utr}).\n\nRef {case_code}.\n{company}",
    },
}
LINK = re.compile(r"https?://|www\.|/api/", re.I)
FIELD = re.compile(r"{([a-z_]+)}")
RETRY_MINUTES = (5, 30, 120)


def now() -> datetime:
    return datetime.now(UTC)


def check_template(event: str, subject: str | None, body: str) -> str | None:
    """None when fine, else the problem: no links (confidential documents go through the portal), only known fields."""
    if event not in EVENTS:
        return "Unknown event"
    text = f"{subject or ''}\n{body}"
    if LINK.search(text):
        return "Templates can't contain links: documents are shared through the customer portal, never as open links"
    allowed = set(BASE) | set(EVENTS[event]["fields"])
    unknown = sorted(set(FIELD.findall(text)) - allowed)
    if unknown:
        return f"Unknown fields: {', '.join('{' + u + '}' for u in unknown)}. Available: {', '.join('{' + a + '}' for a in sorted(allowed))}"
    return None


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(t: CommTemplate | dict, ctx: dict) -> tuple[str | None, str]:
    subj, body = (
        (t.subject, t.body) if isinstance(t, CommTemplate) else (t.get("subject"), t["body"])
    )
    c = _Safe({k: ("" if v is None else v) for k, v in ctx.items()})
    return (subj.format_map(c) if subj else None), body.format_map(c)


def money(n) -> str:
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail]) if parts else tail


async def emit(
    db,
    event: str,
    case: PostSalesCase,
    ctx: dict,
    ref: str | int,
    attachment: tuple[str, str] | None = None,
    to: tuple[str | None, str | None] | None = None,
) -> list[CommMessage]:
    """Queue the customer messages for an event. Safe to call twice for the same ref: duplicates are ignored.
    `to` = (email, name) sends to someone other than the customer (e.g. the bank), by email only; the customer's
    consent rules don't apply to them, and the message is still kept in the customer's history."""
    project_id = case.booking.project_id
    tpls = list(
        await db.scalars(
            select(CommTemplate).where(
                CommTemplate.event == event, CommTemplate.status == "approved"
            )
        )
    )
    chosen: dict[str, CommTemplate] = {}
    for t in sorted(
        tpls, key=lambda x: x.project_id is not None
    ):  # a project's own template overrides the general one
        if t.project_id in (None, project_id):
            chosen[t.channel] = t
    if not chosen:
        return []
    profile = await db.scalar(select(CustomerProfile).where(CustomerProfile.case_id == case.id))
    b = case.booking
    from app.models.project_legal import ProjectLegal

    legal = await db.scalar(select(ProjectLegal).where(ProjectLegal.project_id == project_id))
    name = (
        (profile.legal_name if profile and profile.legal_name else None)
        or b.customer_name
        or b.lead.name
    )
    full = {
        "customer": name,
        "project": b.project.name,
        "unit": b.unit.unit_no,
        "case_code": f"PSC-{case.id:05d}",
        "company": (
            legal.developer_legal_name if legal and legal.developer_legal_name else "Flatons"
        ),
        **{k: (money(v) if k == "amount" and isinstance(v, int) else v) for k, v in ctx.items()},
    }
    out = []
    for ch, t in chosen.items():
        status, reason = "queued", None
        recipient = (profile.email if ch == "email" else profile.mobile) if profile else None
        if to is not None:
            if ch != "email":
                continue
            recipient = to[0]
            if not recipient:
                status, reason = "skipped", "No email address for the recipient"
        elif profile is None or (
            profile.consent_electronic_at is None and not EVENTS[event].get("transactional")
        ):
            status, reason = (
                "skipped",
                "No consent to electronic communication on file: send by letter",
            )
        elif not recipient:
            status, reason = (
                "skipped",
                f"No {'email address' if ch == 'email' else 'mobile number'} on file",
            )
        elif ch == "whatsapp" and not profile.contact_whatsapp:
            status, reason = "skipped", "The customer hasn't opted in to WhatsApp"
        elif not t.mandatory and not getattr(profile, f"contact_{ch}", True):
            status, reason = "skipped", f"The customer opted out of {ch}"
        subj, body = render(t, full)
        m = CommMessage(
            case_id=case.id,
            event=event,
            template_id=t.id,
            template_version=t.version,
            channel=ch,
            recipient=recipient,
            recipient_name=(to[1] or recipient) if to is not None else name,
            subject=subj,
            body=body,
            status=status,
            reason=reason,
            send_after=now() + timedelta(minutes=t.delay_minutes),
            dedupe_key=f"{event}:{ref}:{ch}:{t.id}"[:200],
            attachment_path=attachment[0] if attachment and ch == "email" else None,
            attachment_name=attachment[1] if attachment and ch == "email" else None,
        )
        try:
            async with db.begin_nested():
                db.add(m)
                await db.flush()
            out.append(m)
        except IntegrityError:
            pass  # already queued for this event and reference
    return out


def channel_ready(channel: str) -> str | None:
    """None when the channel can send, else why it can't yet."""
    s = get_settings()
    if channel == "email":
        return (
            None
            if s.smtp_host and s.smtp_from
            else "Email isn't set up yet (SMTP settings on the server)"
        )
    return f"{channel.upper() if channel == 'sms' else 'WhatsApp'} provider isn't chosen yet"


def attachment_file(stored: str):
    """The file behind a message attachment ("<folder>/<name>" under FILE_STORAGE_PATH), never outside it."""
    from pathlib import Path

    root = Path(get_settings().file_storage_path).resolve()
    p = (root / stored).resolve()
    if root not in p.parents:
        raise ValueError("Invalid attachment")
    return p


def _send_email(
    to: str, subject: str, body: str, attachment: tuple[str, str] | None = None
) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject or "(no subject)"
    msg.set_content(body)
    if attachment:
        data = attachment_file(attachment[0]).read_bytes()
        msg.add_attachment(
            data,
            maintype=(mimetypes.guess_type(attachment[1])[0] or "application/octet-stream").split(
                "/"
            )[0],
            subtype=(mimetypes.guess_type(attachment[1])[0] or "application/octet-stream").split(
                "/"
            )[1],
            filename=attachment[1],
        )
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
        if s.smtp_tls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_pass)
        smtp.send_message(msg)


SENDERS = {"email": _send_email}


async def dispatch(db, at: datetime | None = None, senders: dict | None = None) -> dict:
    """Send what's due. Held messages go out once their channel is set up; failures retry, then stop with the reason."""
    at = at or now()
    senders = senders or SENDERS
    counts = {"sent": 0, "failed": 0, "held": 0, "retry": 0}
    due = list(
        await db.scalars(
            select(CommMessage)
            .where(CommMessage.status.in_(["queued", "held"]), CommMessage.send_after <= at)
            .order_by(CommMessage.id)
            .limit(200)
        )
    )
    for m in due:
        blocked = (
            channel_ready(m.channel) if m.channel not in senders or senders is SENDERS else None
        )
        if blocked:
            if m.status != "held":
                counts["held"] += 1
            m.status, m.reason = "held", blocked
            continue
        try:
            if m.attachment_path:
                await asyncio.to_thread(
                    senders[m.channel],
                    m.recipient,
                    m.subject,
                    m.body,
                    attachment=(m.attachment_path, m.attachment_name),
                )
            else:
                await asyncio.to_thread(senders[m.channel], m.recipient, m.subject, m.body)
            m.status, m.sent_at, m.reason = "sent", at, None
            m.attempts += 1
            counts["sent"] += 1
        except Exception as exc:  # noqa: BLE001 - any delivery failure is recorded and retried
            m.attempts += 1
            m.reason = f"{type(exc).__name__}: {exc}"[:500]
            if m.attempts >= len(RETRY_MINUTES) + 1:
                m.status = "failed"
                counts["failed"] += 1
            else:
                m.status, m.send_after = (
                    "queued",
                    at + timedelta(minutes=RETRY_MINUTES[m.attempts - 1]),
                )
                counts["retry"] += 1
    return counts


def queue_staff_email(to: list[str], subject: str, body: str) -> None:
    """Email staff (admins, owners) through the background worker, so a screen never waits on the mail server.
    Staff emails are not part of a customer's communication history."""
    to = sorted({t for t in to if t})
    if not to:
        return
    try:
        from app.tasks.celery_app import celery_app

        celery_app.send_task("comms.staff_email", args=[to, subject, body])
    except Exception:  # noqa: BLE001 - the in-app notification still goes; the mail is best-effort
        import logging

        logging.getLogger(__name__).warning("Couldn't queue a staff email: %s", subject)


def full_link(path: str) -> str:
    """A clickable link for emails: the CRM's address (APP_URL) plus the page."""
    base = (get_settings().app_url or "").rstrip("/")
    return f"{base}{path}" if base else path
