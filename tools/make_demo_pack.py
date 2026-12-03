"""Build the invented 'Demo ISD' pack for prospect demos: two 4packr01 text registers (previous and mock),
one workbook with the Census and the Savings Report. Every name and figure is invented.

Planted findings, so the demo shows what the audit catches:
  * NAVARRO, LUCIA: the proposal used an old salary, so it promises more than payroll delivers.
  * HOLLOWAY, DEREK: low pay, no federal withholding, so the fee is larger than the saving.
  * OKAFOR, GRACE: gross changed between the runs (a stipend in the mock only).
  * PRUITT, SAMUEL: in the proposal, but the mock carries no premium for him.
Usage: python3 tools/make_demo_pack.py [out_dir]"""
import os, sys, random
from reportlab.lib.pagesizes import letter, landscape
from reportlab.pdfgen import canvas
from openpyxl import Workbook

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', 'samples', 'Demo ISD')
os.makedirs(OUT, exist_ok=True)
random.seed(20261203)
PREM, FEE, ER_FEE, TRS, TRSC, MED = 1173.00, 114.00, 15.00, 0.0825, 0.0065, 0.0145
EMPS = [  # last, first, job, annual salary, W-4 status, monthly health pre-tax
    ("ABERNATHY", "CLAIRE", "TEACHER", 61200, "S", 149.00), ("BRANDT", "OSCAR", "TEACHER", 58950, "M", 268.00),
    ("CASTILLO", "MARIA", "COUNSELOR", 72400, "M", 149.00), ("DUNLEAVY", "PATRICK", "PRINCIPAL", 98500, "M", 268.00),
    ("ELLISON", "RUTH", "LIBRARIAN", 63800, "S", 149.00), ("FAIRBANKS", "TODD", "COACH", 66100, "M", 149.00),
    ("GALLAGHER", "NORA", "TEACHER", 57300, "S", 0.00), ("HOLLOWAY", "DEREK", "AIDE", 9600, "S", 0.00),
    ("IVERSON", "PAULA", "NURSE", 69900, "S", 149.00), ("JIMENEZ", "RAUL", "TEACHER", 60450, "M", 268.00),
    ("KENNEDY", "ALAN", "ASST PRINCIPAL", 84300, "M", 268.00), ("LINDQVIST", "EMMA", "TEACHER", 59700, "S", 149.00),
    ("MERCER", "JOHN", "MAINTENANCE", 41200, "M", 149.00), ("NAVARRO", "LUCIA", "TEACHER", 56800, "S", 149.00),
    ("OKAFOR", "GRACE", "TEACHER", 62300, "S", 149.00), ("PRUITT", "SAMUEL", "BUS DRIVER", 34600, "M", 149.00),
    ("QUINLAN", "MEGAN", "DIAGNOSTICIAN", 74800, "S", 149.00), ("ROURKE", "DANIEL", "TEACHER", 58100, "M", 0.00),
    ("SALAZAR", "INES", "SECRETARY", 39800, "S", 149.00), ("THORNTON", "BETH", "TEACHER", 61900, "M", 268.00),
    ("UPTON", "KEVIN", "TECHNOLOGY", 67500, "S", 149.00), ("VALDEZ", "ROSA", "CAFETERIA", 28900, "S", 0.00),
    ("WHITAKER", "JAMES", "TEACHER", 63300, "M", 149.00), ("YOUNGBLOOD", "AMY", "SPEECH PATH", 71200, "S", 149.00)]
BR = {"S": [(0, 0.0), (6400, .10), (18325, .12), (54875, .22), (109750, .24), (203700, .32)],
      "M": [(0, 0.0), (17100, .10), (40950, .12), (114050, .22), (223800, .24), (411700, .32)]}
def fwh(monthly_taxable, st):
    a, tax, b = monthly_taxable * 12, 0.0, BR[st]
    for i, (lo, r) in enumerate(b):
        hi = b[i + 1][0] if i + 1 < len(b) else 1e12
        if a > lo: tax += (min(a, hi) - lo) * r
    return round(tax / 12, 2)
r2 = lambda x: round(x + 1e-9, 2)
def cheque(e, mock, i):
    last, first, job, sal, st, hlth = e
    gross = r2(sal / 12); stip = 0.0
    if mock and last == "OKAFOR": stip = 250.00
    prem = mock and last != "PRUITT"
    tr, tc = r2((gross + stip) * TRS), r2((gross + stip) * TRSC)
    d = {"1TR": tr, "1TC": tc}
    if hlth: d["5CBI"] = hlth
    if prem: d["5WELL"] = PREM
    fed = r2(gross + stip - tr - hlth - (PREM if prem else 0))
    med = r2(gross + stip - (PREM if prem else 0))
    d["1MC"] = r2(med * MED); d["1WH"] = fwh(fed, st)
    if prem: d["8WELL"] = FEE; d["WELL"] = -PREM
    net = r2(gross + stip - sum(d.values()))
    return dict(gross=gross, stip=stip, ded=d, fed=fed, med=med, net=net, base={"1MC": med, "1WH": fed, "1TR": r2(gross + stip), "1TC": r2(gross + stip)})
FLAGS = {"1TR": ("RET", "DS"), "1TC": ("RET", ""), "1MC": ("TAX M", ""), "1WH": ("TAX D", ""), "5CBI": ("OTH", "DS"),
         "5WELL": ("MSC", "DSF"), "8WELL": ("TS2", ""), "WELL": ("MSC", "")}
ORDER = ["1MC", "1TC", "1TR", "1WH", "5CBI", "5WELL", "8WELL", "WELL"]
n2 = lambda v: f"{v:,.2f}"
def register(mock):
    title = "SPEC /MOCK" if mock else "REGULAR  "
    L, C = [], {}
    for i, e in enumerate(EMPS):
        last, first, job, sal, st, hlth = e
        c = cheque(e, mock, i); C[(last, first)] = c
        code = (last[:5] + first[:3]).ljust(8) + "000"
        L += [f" {900051000 + i:9d} {code} {last}, {first:<16s}  {job[:5]:5s} {job[:15]:15s} ACH      MAR:{st}   FED:{st}   STA: 0/{st}   TAX STA: TX   CHK TYP: R   LOC:101",
              f"                                     2020 OR AFTER W-4: YES      STEP 3:               0   STEP 4A:          0.00   STEP 4B:          0.00   STEP 2: NO",
              f"     ** P {job[:5]:5s} {job[:20]:20s} {n2(c['gross']):>14s}     1.0000   {n2(c['gross']):>12s}    1 199 E 11 6119 00 101 0 11 000      12   12 10/06/2026 10/06/2026"]
        if c["stip"]: L.append(f"     ** P STIP  STIPEND              {n2(c['stip']):>14s}     1.0000   {n2(c['stip']):>12s}    1 199 E 11 6119 00 101 0 11 000      12   12 10/06/2026 10/06/2026")
        L += ["        -------------PAY INFO------------    | --------------------------DEDUCTIONS--------------------------    | ------------BENEFITS------------",
              "        CODE       CURR AMT       CURR YTD   | CODE       CURR AMT        CURR BASE            YTD AMT GRP TYP PRETAX  | CODE     CURR AMT   GRP TYP"]
        pay = [("Primary " + job[:5], c["gross"])] + ([("        STIP", c["stip"])] if c["stip"] else [])
        dl = [k for k in ORDER if k in c["ded"]]
        for j in range(max(len(pay), len(dl))):
            left = f"{pay[j][0]:<13s}{n2(pay[j][1]):>12s} {n2(pay[j][1] * 10):>14s} " if j < len(pay) else " " * 45
            if j < len(dl):
                k = dl[j]; grp, fl = FLAGS[k]; base = c["base"].get(k)
                mid = f" {k:<6s} {n2(c['ded'][k]):>12s} {n2(base) if base else '':>16s} {n2(c['ded'][k] * 10):>18s} {grp:<6s} {fl:<6s}"
            else: mid = " " * 75
            L.append(f"{left:<45s}|{mid:<76s}|")
        L += [f"    TOTALS      {n2(c['gross'] + c['stip']):>14s} {n2((c['gross'] + c['stip']) * 10):>14s} | {'':10s}{n2(sum(c['ded'].values())):>12s}",
              f"  FED TX GRS   {n2(c['fed']):>12s}     STA TX GRS   {n2(c['fed']):>12s}     FICA GROSS   {n2(0):>10s}     MED GROSS   {n2(c['med']):>12s}     NET AMOUNT   {n2(c['net']):>12s}", "", ""]
    tg = sum(c["gross"] + c["stip"] for c in C.values()); ret = sum(c["ded"]["1TR"] for c in C.values())
    othD = sum(v for c in C.values() for k, v in c["ded"].items() if FLAGS[k][1].startswith("D") and k != "1TR")
    othF = sum(v for c in C.values() for k, v in c["ded"].items() if "F" in FLAGS[k][1])
    fg, mg = sum(c["fed"] for c in C.values()), sum(c["med"] for c in C.values())
    assert abs(tg - ret - othD - fg) < 0.02, (tg, ret, othD, fg)
    T = ["", "********************************PAYROLL TOTALS********************************      *******EMPLOYEE COUNTS*******",
         "                                                FEDERAL             STATE              MEDICARE",
         f"TOTAL GROSS PAY                       :  {n2(tg):>14s}  {n2(tg):>14s}  {n2(tg):>14s}      TOTAL EMPLOYEES        :   {len(C)}",
         f"TOTAL TSA'S - BEFORE TAX              :  {n2(0):>14s}  {n2(0):>14s}  {n2(0):>14s}",
         f"TOTAL TAX SHELTERED RETIREMENT:          {n2(ret):>14s}  {n2(ret):>14s}  {n2(0):>14s}",
         f"TOTAL OTHER BEF TAX DEDUCTIONS:          {n2(othD):>14s}  {n2(othD):>14s}  {n2(othF):>14s}",
         f"TOTAL TAXABLE GROSS                   :  {n2(fg):>14s}  {n2(fg):>14s}  {n2(mg):>14s}", "",
         "***************DEDUCTION/BENEFIT LEGEND**************", "Pretax: D = Federal   S = State   F = FICA/Medicare", "",
         "     ************************ End of report ************************"]
    path = os.path.join(OUT, f"Demo ISD - {'Mock' if mock else 'Previous'}.pdf")
    pdf = canvas.Canvas(path, pagesize=landscape(letter)); pdf.setTitle("Check Register for Payroll Run"); pdf.setAuthor(""); pdf.setCreator(""); pdf.setProducer("")
    per, lines, page = 52, L + T, 0
    for s in range(0, len(lines), per):
        page += 1; pdf.setFont("Courier", 5.6); y = 590
        for h in [f"  4packr01.p-4                                   DEMO INDEPENDENT SCHOOL DISTRICT                                     8:54 AM   10/06/26",
                  f"  05.26.06.00.00-12.8-             Check Verification Register for Payroll Run: {title}                        PAGE: {page:>9d}",
                  "                                             CHECK DATE 09/30/2026 - Detail Report", ""]:
            pdf.drawString(14, y, h); y -= 10
        for ln in lines[s:s + per]:
            pdf.drawString(14, y, ln); y -= 10
        pdf.showPage()
    pdf.save(); return C
P, M = register(False), register(True)
wb = Workbook(); sr = wb.active; sr.title = "Savings Report - Ascender"; ce = wb.create_sheet("Census")
sr.append(['First Name', 'Last Name', 'Annual Salary', 'Salary With Buffer', 'Salary With Buffer And Premium', 'Work State', 'State Tax Before Premium',
           'State Tax After Premium State Savings', 'State Savings', 'Federal Tax Before Premium', 'Federal Tax After Premium', 'Federal Savings',
           'Social Security Savings', 'Medicare Savings', 'EE Gross Monthly Savings', 'EE Monthly Fee', 'Employee Monthly Allotment', 'ER Gross Annual Savings',
           'ER Monthly Fee', 'ER Annual Net Savings', 'Monthly Total Fee', 'Taxable Wages Difference Annual', 'Taxable Income Before', 'Taxable Income After',
           'Employee', 'Family', 'Wellness Program', 'Client Employee ID'])
ce.append(['Client Name', 'Employee Last Name', 'Employee First Name', 'Employee ID', 'State', 'Gross Annual TAXABLE Wages', 'Pay Frequency', 'Federal W-4 Marital Status',
           'Is W-4 2019 or earlier or 2020?', 'Federal W-4 Dependents Claimed', 'W-4 2020 Is box in Step 2c checked? "Y" or "N"', 'W-4 2020 Total of step 3',
           'State Marital Withholding Status', 'State Withholding Dependents', 'Group Health (Employee Monthly Contribution)', 'Currently Pre-tax Y-Yes N-No',
           'Other (Monthly Pre-Taxed Deduction $ Amounts)', '401-k/IRA Monthly Amount', 'SocialSec', 'Medicare', 'Run as Actual Salary',
           'Run @ number of payperiods or Date of Hire', 'Date of Hire', 'Gusto Hourly Y or N', 'Additional Federal', 'Additional State'])
for i, (last, first, job, sal, st, hlth) in enumerate(EMPS):
    psal = 76400 if last == "NAVARRO" else sal          # planted: the proposal used an old salary
    g = r2(psal / 12); tr = r2(g * TRS); fb = r2(g - tr - hlth); fa = r2(fb - PREM)
    wb_, wa = fwh(fb, st), fwh(fa, st); fs = r2(wb_ - wa); ms = r2(PREM * MED); gs = r2(fs + ms)
    sr.append([first.title(), last.title(), f"{psal:.2f}", psal, psal - PREM * 12, "TX", "0.00", "0.00", 0, f"{wb_:.2f}", f"{wa:.2f}", fs, 0, ms, gs, FEE,
               r2(gs - FEE), r2(ms * 12), ER_FEE, r2(ms * 12 - ER_FEE * 12), FEE + ER_FEE, PREM * 12, fb, fa, 1, 0, PREM, f"D{1001 + i}"])
    ce.append(["Demo ISD", last.title(), first.title(), f"D{1001 + i}", "TX", psal, 12, st, 2020, None, "N", None, None, None, None, None, hlth or None,
               tr, "N", "Y", None, None, None, None, None, None])
wb.properties.creator = ""; wb.save(os.path.join(OUT, "Demo ISD - Census and Proposal.xlsx"))
for k in [("NAVARRO", "LUCIA"), ("HOLLOWAY", "DEREK"), ("OKAFOR", "GRACE"), ("PRUITT", "SAMUEL"), ("ABERNATHY", "CLAIRE")]:
    print(k, "take home before", P[k]["net"], "after", M[k]["net"], "change", r2(M[k]["net"] - P[k]["net"]))
print("written to", os.path.abspath(OUT))
