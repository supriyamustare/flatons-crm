"""Welcome and CRM introduction emails: users.mobile, bookings.commitments and the two draft templates

Revision ID: 2f7a9c1e4b60
Revises: 8c4d2e6f1a37
Create Date: 2026-12-08 12:40:00

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "2f7a9c1e4b60"
down_revision: str | Sequence[str] | None = "8c4d2e6f1a37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WELCOME = 'Date: {date}\n\nDear {customer},\n\nGreetings from {company}!\n\nCongratulations on your new home!\n\nIt gives us immense pleasure to welcome you to the {project} family. We sincerely thank you for placing your trust in us and choosing our project for this important milestone in your life.\n\nAs part of our commitment to transparency and a positive customer experience, we would like to formally share below the key details of your booking, including the flat configuration, commercial aspects and important terms and conditions as discussed and communicated during the sales process.\n\n1. Property & Booking Details\nProject Name: {project}\nFlat/Unit Number: {unit}\nBuilding/Tower: {tower}\nFloor: {floor}\nFlat Configuration: {configuration}\nCarpet Area: {carpet_area}\nParking Details: {parking}\nChannel Partner: {channel_partner}\n\n2. Commercial Details\nBasic Sale Price: {basic_price}\nOther Applicable Charges: {other_charges}\nTaxes/GST (if applicable): {gst}\nTotal Agreement Value (excluding GST): {agreement_value}\nAdditional Charges, if any: {additional_charges}\nBooking Amount Paid: {booking_amount}\nBalance Payment (including GST and additional charges): {balance}\n\n3. Key Terms, Conditions & Commitments\nThe following key terms and details were communicated and discussed with you at the time of booking:\nPayment Plan: {payment_plan}\nPossession Timeline: {possession_timeline}\nSpecifications & Amenities: {specifications}\nParking Allocation/Entitlement: {parking_allocation}\nMaintenance & Other Charges: {maintenance}\nAdditional Commitments, if any: {commitments}\nOther Important Terms & Conditions: {other_terms}\n\n4. Client Acknowledgement & Confirmation\nWe request you to kindly review the above details and confirm that the information pertaining to your flat, project, commercial terms, specifications, amenities and key commitments accurately reflects what was communicated and understood during the sales discussions.\n\nIn case of any discrepancy, clarification or additional commitment discussed during the sales process that is not reflected above, we request you to kindly bring it to our attention so that the same can be reviewed and appropriately addressed.\n\nClient Confirmation:\nPlease reply to this email with the following confirmation: "I/We have reviewed the above-mentioned details and confirm that they accurately reflect my/our understanding of the key property details, commercial terms and commitments communicated during the booking process, subject to the executed Agreement for Sale and applicable project documents."\n\nOnce again, we thank you for choosing {company} and assure you of our continued support throughout your journey with us.\n\nOur relationship goes beyond the purchase of your home. Our CRM team will remain your dedicated point of contact for communication, updates, assistance and resolution of queries during your association with the project.\n\nWe look forward to making your home-buying journey a smooth, transparent and memorable experience.\n\nWarm Regards,\n{crm_name}\n{crm_designation}\n{project}\nMobile: {crm_mobile}\n{company}'
INTRO = "Date: {date}\n\nDear {customer},\n\nGreetings from {company}!\n\nIt gives me great pleasure to welcome you and introduce myself as your dedicated Customer Relationship Manager (CRM) for {project}.\n\nMy name is {crm_name}, and I will be your primary point of contact for all client-related communication and coordination throughout the project. I will be responsible for ensuring seamless communication, addressing your queries and concerns, facilitating timely updates, and providing you with a smooth and positive client experience.\n\nI strongly believe that effective communication, transparency and prompt resolution of concerns are essential to building a strong and lasting relationship. I assure you of my commitment to providing the necessary support and assistance and ensuring that your association with us is pleasant and hassle-free.\n\nShould you have any queries, require assistance or wish to share any feedback, please feel free to contact me directly. I will be happy to assist you.\n\nI look forward to establishing a long-term association with you and making your experience with us a rewarding one.\n\nWarm Regards,\n{crm_name}\n{crm_designation}\n{project}\nMobile: {crm_mobile}\nEmail: {crm_email}\n{company}"


def upgrade() -> None:
    op.add_column("users", sa.Column("mobile", sa.String(length=20), nullable=True))
    op.add_column("bookings", sa.Column("commitments", sa.Text(), nullable=True))
    # Starting drafts from the company's formats (approved under Communications before use)
    t = sa.table(
        "comm_templates",
        sa.column("event"),
        sa.column("channel"),
        sa.column("version"),
        sa.column("language"),
        sa.column("subject"),
        sa.column("body"),
        sa.column("mandatory"),
        sa.column("delay_minutes"),
        sa.column("status"),
    )
    base = {
        "channel": "email",
        "version": 1,
        "language": "English",
        "mandatory": False,
        "delay_minutes": 0,
        "status": "draft",
    }
    op.bulk_insert(
        t,
        [
            {
                **base,
                "event": "booking_welcome",
                "subject": "Welcome to {project} – Confirmation of Flat Details & Commercial Terms",
                "body": WELCOME,
            },
            {
                **base,
                "event": "crm_introduction",
                "subject": "Welcome & Introduction – Your Dedicated CRM Manager",
                "body": INTRO,
            },
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM comm_messages WHERE event IN ('booking_welcome', 'crm_introduction')")
    op.execute("DELETE FROM comm_templates WHERE event IN ('booking_welcome', 'crm_introduction')")
    op.drop_column("bookings", "commitments")
    op.drop_column("users", "mobile")
