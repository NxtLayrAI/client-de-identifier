"""Things that must never be removed: the product, provider and government
names advice and accounting documents depend on.

The firm's own details (its name, advisers, address, licence and ABN or company
number) are added by the user in Settings > Never remove, stored in the key file.
"""

FIRM: list[str] = []

# Names spaCy tends to tag as people or companies that advice documents need.
INSTITUTIONS = [
    "Centrelink", "Services Australia", "Department of Veterans' Affairs", "DVA",
    "ATO", "Australian Taxation Office", "ASIC", "APRA", "AFCA", "Medicare",
    "AustralianSuper", "Australian Super", "Aware Super", "Australian Retirement Trust",
    "Hostplus", "HESTA", "Cbus", "UniSuper", "Rest", "REST Super", "CareSuper",
    "Colonial First State", "CFS", "MLC", "AMP", "BT", "BT Panorama", "Netwealth",
    "HUB24", "Macquarie", "Mercer", "Insignia", "IOOF", "OnePath", "TAL", "Zurich",
    "AIA", "MetLife", "Resolution Life", "Challenger", "Allianz Retire+",
    "GESB", "Spirit Super", "Vanguard", "BlackRock", "iShares", "Magellan",
    "ChantWest", "Chant West", "SuperRatings", "Lonsec", "Morningstar", "Zenith",
    "RetireMap", "Xplan", "Iress", "Midwinter",
    "Commonwealth Bank", "CommBank", "CBA", "Westpac", "ANZ", "NAB",
    "National Australia Bank", "Bankwest", "St George", "ING", "Suncorp",
    "Bendigo Bank", "Bank of Queensland", "BOQ", "Macquarie Bank",
    "Age Pension", "Commonwealth Seniors Health Card", "Pension Concession Card",
    "Statement of Advice", "Record of Advice", "Strategies Workpaper",
    "Evidence Pack", "Fact Find", "Claude",
    "Western Australia", "New South Wales", "Queensland",
    "South Australia", "Tasmania", "Northern Territory",
    "Australian Capital Territory", "Australia",
    # UK pensions and tax.
    "HMRC", "HM Revenue & Customs", "HM Revenue and Customs", "DWP",
    "Department for Work and Pensions", "Pension Service", "International Pension Centre",
    "Standard Life", "Aviva", "Phoenix", "Scottish Widows", "Royal London", "Prudential",
    "Quilter", "Legal & General", "Hargreaves Lansdown", "AJ Bell", "NHS", "FCA",
    "Financial Conduct Authority", "The Pensions Regulator", "SIPP", "QROPS",
    "Self-Invested Personal Pension", "Qualifying Recognised Overseas Pension Scheme",
    "Pension Commencement Lump Sum", "PCLS", "State Pension", "United Kingdom",
    "England", "Scotland", "Wales", "Northern Ireland",
]

# Capitalised words NER sometimes calls a person but which are never names here.
NOT_NAMES = set("""
Advice Adviser Advisor Account Accounts Age Allocation Annuity Asset Assets
Balance Beneficiary Binding Cash Client Clients Company Contribution Death
Director Dear Estate Executor Fee Fees Financial Fund Funds Growth Income
Insurance Investment Investments Joint Life Limited Member Mr Mrs Ms Miss Dr
Partner Pension Personal Phase Planner Policy Portfolio Projection Property
Retirement Risk Scenario Single Smsf SMSF Spouse Statement Strategy Super
Superannuation Tax Total Trust Trustee Trauma Will Wealth Yours Regards Sincerely
Kind Thanks Page Date Name Signature Signed Option Recommendation Summary Pty Ltd
Replace Preferred Surname Given Status Choice Profile Snapshot Family Contact
Retired Employment Employed Owner Risks Risk Identifying Appendix Balanced
Australian Downsizer Medicare Aware Acclaim Toc Contents Table Section Schedule
Insurer Lender Provider Product Platform Benefit Benefits Premium Premiums
Objectives Goals Needs Scope Limitations Warning Disclosure Important Notice
Authority Consent Acknowledgement Declaration Adviser's Client's Details Personal
Address Phone Mobile Email Occupation Employer Salary Wage Gross Net Annual Monthly
Weekly Fortnightly Current Proposed Existing Recommended Alternative Strategy
Strategies Considered Reason Reasons Benefits Consequences Cost Costs Ongoing
Upfront Implementation Review Reviews Service Services Agreement Fee Commission
Super Fund Account Based Transition Accumulation Defined Lifetime Term TPD Income
Protection Health Card Centrelink Pension Allowance JobSeeker Carer Payment
Total Sub Subtotal Notes Note Comments Yes No Nil None Unknown Other Mr Mrs
SIPP Sipp QROPS Qrops PCLS Crystallised Uncrystallised Drawdown Scheme Schemes
Transfer Lump Sum Commencement Occupational Workplace Provident Isle Man Guernsey
""".split())

STATES = ["WA", "NSW", "VIC", "QLD", "SA", "TAS", "NT", "ACT"]
