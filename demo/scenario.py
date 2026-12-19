"""The demonstration scenario: plain data, nothing else.

ALL OF THIS IS SYNTHETIC. The business, the people, the addresses and every
number were made up for the demonstration. It is not part of any evaluation
fixture and no measured result in this repository was computed on it.

The story, in three acts:

  1. A bicycle shop moved across the harbour. Its older documents (loan
     application, tax transcript, directory listing) carry the tax id and the
     old address; its newer ones (registry extract, bank statement, directory
     listing) carry the new address and no tax id. Nothing ties the two sets
     together, so the system keeps TWO entities, and an investigation of the
     pair ends in an honest "undetermined".
  2. A new document arrives: the state's statement of change of principal
     office, which names the old address. It joins the newer record set; only
     that entity is recomputed, and the question is open again.
  3. Investigated again, the filing's line is cited; the deterministic verifier
     accepts it (a registry document of one side states the other side's
     address, the names agree, there is one tax id); the two entities merge and
     the profile changes.

Beside the story stands a COUNTER-EXAMPLE that must stay open however often it
is asked (COUNTEREXAMPLE below): a sailmaker with a look-alike listing in
another town, and two tax transcripts that state different receipts for one year.
No document decides either question, so the right outcome is an abstention.
"""
from __future__ import annotations

BUSINESS = "Harborview Bicycle Works LLC"
OLD_ADDRESS = "18 Wharf Street, Portland, ME 04101"
NEW_ADDRESS = "240 Ocean Street, South Portland, ME 04106"


def _doc(source_type: str, source_system: str, external_id: str, document_date: str,
         raw_text: str) -> dict:
    return {"source_type": source_type, "source_system": source_system,
            "external_id": external_id, "document_date": document_date, "raw_text": raw_text}


# ---- Act 1: what is in the system before the new evidence -------------------
OLD_APPLICATION = _doc("application", "loan_portal", "demo-old-application", "2023-03-10", """\
SMALL BUSINESS LOAN APPLICATION
Business Name: Harborview Bicycle Works LLC
EIN: 84-5550142
Phone: (207) 555-0142
Business Address: 18 Wharf Street, Portland, ME 04101
Date Established: 2016-03-22
Annual Revenue (FY2022): $455,000
Owner: Maren Thibodeau
""")

OLD_TRANSCRIPT = _doc("tax_transcript", "irs_transcript", "demo-old-transcript", "2023-04-20", """\
ACCOUNT TRANSCRIPT
Taxpayer Name: HARBORVIEW BICYCLE WORKS LLC
Taxpayer Identification Number: 84-5550142
Address: 18 Wharf Street, Portland, ME 04101
Tax Period Ending: Dec. 31, 2022
Gross Receipts: $431,870
""")

OLD_DIRECTORY = _doc("directory", "web_directory", "demo-old-directory", "2023-06-01", """\
Listing Name: Harborview Bicycle Works
Location: 18 Wharf St, Portland, ME 04101
Phone: 207-555-0142
Category: Bicycle sales and repair
""")

NEW_REGISTRY = _doc("registry", "me_sos", "demo-new-registry", "2025-01-15", """\
MAINE SECRETARY OF STATE - BUSINESS ENTITY SUMMARY
Entity Name: Harborview Bicycle Works LLC
Entity Status: Active
Formation Date: 2016-03-22
Principal Office: 240 Ocean Street, South Portland, ME 04106
""")

NEW_BANK_STATEMENT = _doc("bank_statement", "bank_core", "demo-new-bank", "2025-02-28", """\
Account Holder: Harborview Bicycle Works LLC
Mailing Address: 240 Ocean Street, South Portland, ME 04106
Statement Period: 2025-02-01 to 2025-02-28
Total Deposits: $38,412.50
""")

NEW_DIRECTORY = _doc("directory", "web_directory", "demo-new-directory", "2025-03-05", """\
Listing Name: Harborview Bicycle Works
Location: 240 Ocean St, South Portland, ME 04106
Category: Bicycle sales and repair
""")

ACT_1 = [OLD_APPLICATION, OLD_TRANSCRIPT, OLD_DIRECTORY,
         NEW_REGISTRY, NEW_BANK_STATEMENT, NEW_DIRECTORY]

# ---- Act 2: the new evidence -------------------------------------------------
CHANGE_OF_OFFICE = _doc("registry", "me_sos", "demo-change-of-office", "2025-01-10", """\
MAINE SECRETARY OF STATE - STATEMENT OF CHANGE OF PRINCIPAL OFFICE
Entity Name: Harborview Bicycle Works LLC
Principal Office: 240 Ocean Street, South Portland, ME 04106
Filing note: Former principal office at 18 Wharf Street, Portland, ME 04101 vacated effective 2025-01-02.
""")

# ---- The counter-example: questions that no document decides ------------------
COUNTER_BUSINESS = "Casco Bay Sailmakers Inc"
COUNTEREXAMPLE = [
    # Same trade name, another town, another phone, nothing else: maybe a second
    # loft, maybe another firm. Nothing here says which.
    _doc("directory", "web_directory", "demo-lookalike-listing", "2024-10-11", """\
Listing Name: Casco Bay Sailmakers
Location: 12 Tillson Avenue, Rockland, ME 04841
Phone: 207-555-0163
Category: Sail lofts and canvas work
"""),
    # Two tax transcripts for the same year that state different gross receipts.
    # Same source type, same date, no note saying which was superseded: two
    # documents of equal authority, no winner. The value stays UNRESOLVED, and
    # the verifier would refuse a choice that cites nothing new.
    _doc("tax_transcript", "irs_transcript", "demo-transcript-a", "2024-04-22", """\
ACCOUNT TRANSCRIPT
Taxpayer Name: CASCO BAY SAILMAKERS INC
Taxpayer Identification Number: 01-5550977
Address: 77 Custom House Wharf, Portland, ME 04101
Tax Period Ending: Dec. 31, 2023
Gross Receipts: $1,034,000
"""),
    _doc("tax_transcript", "document_upload", "demo-transcript-b", "2024-04-22", """\
ACCOUNT TRANSCRIPT
Taxpayer Name: CASCO BAY SAILMAKERS INC
Taxpayer Identification Number: 01-5550977
Address: 77 Custom House Wharf, Portland, ME 04101
Tax Period Ending: Dec. 31, 2023
Gross Receipts: $1,196,400
"""),
]

# A few unrelated businesses so the lists are not empty around the story.
BACKGROUND = [
    _doc("registry", "me_sos", "demo-bg-1", "2024-05-02", """\
MAINE SECRETARY OF STATE - BUSINESS ENTITY SUMMARY
Entity Name: Casco Bay Sailmakers Inc
Entity Status: Active
Formation Date: 2009-08-14
Principal Office: 77 Custom House Wharf, Portland, ME 04101
"""),
    _doc("application", "loan_portal", "demo-bg-2", "2024-07-19", """\
SMALL BUSINESS LOAN APPLICATION
Business Name: Casco Bay Sailmakers Inc
EIN: 01-5550977
Phone: (207) 555-0177
Business Address: 77 Custom House Wharf, Portland, ME 04101
Annual Revenue (FY2023): $1,280,000
"""),
    _doc("registry", "me_sos", "demo-bg-3", "2024-09-30", """\
MAINE SECRETARY OF STATE - BUSINESS ENTITY SUMMARY
Entity Name: Stroudwater Print & Sign LLC
Entity Status: Active
Formation Date: 2019-11-05
Principal Office: 9 Westbrook Street, Portland, ME 04102
"""),
]
