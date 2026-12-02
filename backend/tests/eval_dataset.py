"""Synthetic retrieval-evaluation dataset with known answers (fictional company "Northwind Labs").

Each question names the document that answers it and a short phrase that appears only in the
answer-bearing passage. Some questions are deliberate paraphrases with little word overlap, so the
lexical local embedder is *not* expected to get everything right. Negative questions have no answer.
"""

from __future__ import annotations

DOCUMENTS: dict[str, str] = {
    "travel-policy.md": """# Travel Policy

## Booking
All flights must be booked through the Skyline travel portal at least 14 days before departure.
Economy class is mandatory for flights shorter than six hours.

## Hotels
Hotel stays are reimbursed up to 160 EUR per night in capital cities and 110 EUR elsewhere.

## Per diem
Employees receive a daily allowance of 38 EUR for meals while travelling abroad.

## Approvals
Trips outside the European Union need approval from a department director.
""",
    "it-security.md": """# IT Security Standard

## Passwords
Passwords must be at least 16 characters long and are rotated every 180 days.

## Multi-factor authentication
Hardware security keys are required for administrators of production systems.

## Incidents
Suspected phishing emails must be forwarded to phish@northwind.example within one hour.

## Devices
Company laptops must enable disk encryption and lock the screen after five minutes of inactivity.
""",
    "benefits.md": """# Employee Benefits

## Health
Northwind Labs pays 80 percent of the private health insurance premium for employees and children.

## Pension
The company matches pension contributions up to 5 percent of gross salary.

## Learning budget
Every employee has an annual learning budget of 1,200 EUR for courses, books and conferences.

## Parental leave
Parents receive 20 weeks of fully paid parental leave regardless of gender.
""",
    "product-faq.md": """# Orbit Analytics FAQ

## Data retention
Orbit keeps raw event data for 13 months; aggregated reports are retained indefinitely.

## Export
Customers can export dashboards as CSV or PDF from the share menu.

## Uptime
The service level agreement guarantees 99.95 percent monthly availability.

## Regions
Customer data is hosted in Dublin for EU customers and in Oregon for US customers.
""",
    "onboarding.md": """# Onboarding Guide

## First day
New hires collect their badge from reception on the ground floor at 9:30.

## Buddy programme
Each newcomer is paired with a buddy from a different team for the first three months.

## Equipment
Laptops are shipped to the home address five working days before the start date.

## Probation
The probation period lasts six months and ends with a review meeting with the manager.
""",
    "office.md": """# Office Handbook

## Opening hours
The Berlin office is open from 7:00 to 21:00 on weekdays and closed on public holidays.

## Parking
Twelve parking spaces are available in the underground garage and must be reserved via the app.

## Pets
Dogs are welcome on the third floor if they are vaccinated and registered with facilities.

## Kitchen
Fresh fruit is delivered every Monday and Thursday morning.
""",
}

# (question, expected document, phrase in the answer-bearing chunk)
QUESTIONS: list[tuple[str, str, str]] = [
    ("How far in advance must flights be booked?", "travel-policy.md", "14 days"),
    ("What is the hotel reimbursement limit in capital cities?", "travel-policy.md", "160 EUR"),
    ("How much is the daily meal allowance abroad?", "travel-policy.md", "38 EUR"),
    ("Who approves trips outside the European Union?", "travel-policy.md", "department director"),
    ("How long must passwords be?", "it-security.md", "16 characters"),
    ("Where should phishing emails be forwarded?", "it-security.md", "phish@northwind"),
    ("When does the laptop screen lock?", "it-security.md", "five minutes"),
    (
        "What do administrators of production systems need for MFA?",
        "it-security.md",
        "Hardware security keys",
    ),
    ("What share of health insurance does the company pay?", "benefits.md", "80 percent"),
    ("How much does the company match for pension contributions?", "benefits.md", "5 percent"),
    ("What is the annual learning budget?", "benefits.md", "1,200 EUR"),
    ("How many weeks of parental leave do parents get?", "benefits.md", "20 weeks"),
    ("How long is raw event data retained?", "product-faq.md", "13 months"),
    ("In which formats can dashboards be exported?", "product-faq.md", "CSV or PDF"),
    ("What availability does the SLA guarantee?", "product-faq.md", "99.95"),
    ("Where is EU customer data hosted?", "product-faq.md", "Dublin"),
    ("Where do new hires collect their badge?", "onboarding.md", "reception"),
    ("How long does the buddy programme last?", "onboarding.md", "three months"),
    ("When are laptops shipped to new employees?", "onboarding.md", "five working days"),
    ("How long is the probation period?", "onboarding.md", "six months"),
    ("When is the Berlin office open?", "office.md", "7:00 to 21:00"),
    ("How do I reserve a parking space?", "office.md", "reserved via the app"),
    ("Can I bring my dog to the office?", "office.md", "Dogs are welcome"),
    ("When is fresh fruit delivered?", "office.md", "Monday and Thursday"),
    # Paraphrases with little lexical overlap (hard for lexical retrieval).
    ("What is the per-night cap for accommodation in big cities?", "travel-policy.md", "160 EUR"),
    ("How often do I need to change my login secret?", "it-security.md", "180 days"),
    ("Does the firm contribute to retirement savings?", "benefits.md", "5 percent"),
    ("Can I bring an animal to work?", "office.md", "Dogs are welcome"),
]

NEGATIVE_QUESTIONS: list[str] = [
    "What is the capital of Australia?",
    "Who won the football world cup in 1998?",
    "What is the recommended tyre pressure for a bicycle?",
    "How do volcanoes form?",
]
