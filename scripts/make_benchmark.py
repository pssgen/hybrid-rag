"""Creates the benchmark documents in sample/benchmark. Everything in them is invented. Deterministic, so results can be repeated.
Run: python scripts/make_benchmark.py"""
import io
import json
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "sample" / "benchmark"
random.seed(7)


def font(size, bold=False):
    for n in (("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def annual_report():
    """Text PDF: headings, running footer, a ruled table with merged header, a table over three pages, a chart image, two columns."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import BaseDocTemplate, Frame, Image as RI, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle
    st, W, H = getSampleStyleSheet(), *A4
    foot = lambda c, d: (c.setFont("Helvetica", 8), c.drawString(60, 30, f"Meridian Robotics Annual Report 2024 - page {d.page}"))
    doc = BaseDocTemplate(str(OUT / "annual_report_2024.pdf"), pagesize=A4, invariant=1)
    doc.addPageTemplates([PageTemplate("one", [Frame(60, 60, W - 120, H - 120)], onPage=foot),
                          PageTemplate("two", [Frame(60, 60, W / 2 - 75, H - 120), Frame(W / 2 + 15, 60, W / 2 - 75, H - 120)], onPage=foot)])
    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.7, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 9)])
    P, H1, H2 = (lambda t: Paragraph(t, st["BodyText"])), (lambda t: Paragraph(t, st["Heading1"])), (lambda t: Paragraph(t, st["Heading2"]))
    seg = [["Segment", "Revenue (EUR m)", "", "Operating margin", ""], ["", "2023", "2024", "2023", "2024"], ["Pallet movers", "61.4", "74.9", "11.2%", "13.5%"],
           ["Heavy haulers", "22.8", "31.0", "6.1%", "7.4%"], ["Shelf scanners", "14.5", "12.1", "-3.0%", "-8.2%"], ["Software subscriptions", "18.3", "27.6", "34.0%", "38.9%"], ["Total", "117.0", "145.6", "12.4%", "15.1%"]]
    t1 = Table(seg)
    t1.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.7, colors.black), ("SPAN", (1, 0), (2, 0)), ("SPAN", (3, 0), (4, 0)), ("SPAN", (0, 0), (0, 1))]))
    cities = ["Aarhus", "Bergen", "Cork", "Dresden", "Espoo", "Faro", "Ghent", "Hull", "Izmir", "Jena", "Kaunas", "Lyon", "Malmo", "Nantes", "Ostrava", "Porto", "Quimper", "Riga", "Split", "Tampere", "Utrecht", "Varna", "Wroclaw", "Ystad", "Zagreb"]
    rows = [["Site", "Country code", "Robots installed", "Uptime (%)"]]
    for i in range(100):
        rows.append([f"{cities[i % 25]} {['Harbour', 'North', 'Airport', 'Central'][i // 25]}", random.choice(["DK", "NO", "IE", "DE", "FI", "PT", "BE", "GB", "FR"]), str(random.randint(4, 60)), f"{random.uniform(93, 99.9):.1f}"])
    rows[38] = ["Lyon North", "FR", "73", "98.4"]   # page 2 of the table
    rows[88] = ["Malmo Central", "SE", "41", "91.7"]  # page 3, the lowest uptime
    t2 = Table(rows, repeatRows=1)
    t2.setStyle(grid)
    im = Image.new("RGB", (900, 420), "white")
    d = ImageDraw.Draw(im)
    d.text((250, 15), "Customer complaints per quarter", fill="black", font=font(28, True))
    for i, (q, v) in enumerate([("Q1", 48), ("Q2", 39), ("Q3", 27), ("Q4", 16)]):
        x = 150 + i * 180
        d.rectangle([x, 370 - v * 6, x + 90, 370], fill=(40, 110, 160))
        d.text((x + 25, 335 - v * 6), str(v), fill="black", font=font(26))
        d.text((x + 25, 378), q, fill="black", font=font(26))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    buf.seek(0)
    filler = ["Demand from cold storage operators grew faster than expected, and two framework agreements were renewed early.", "Component lead times returned to normal levels during the spring, which allowed the assembly hall to run a second shift.",
              "The company moved its spare parts stock to a shared warehouse and cut the average delivery time for replacement wheels.", "Travel between the offices fell again because design reviews are now held online."]
    doc.build([H1("Annual Report 2024"), P("This report covers the financial year from January to December 2024."), H2("Segment results"), P("All segments except shelf scanners grew during the year."), P("Table 1: Revenue and operating margin by segment"), Spacer(1, 6), t1, Spacer(1, 8),
               H2("Workforce"), P("At the end of 2024 the company employed 412 people, up from 365 a year earlier. Voluntary turnover was 7.8 percent."), H2("Outlook"), P("For 2025 the board expects revenue between 165 and 175 million euros. A dividend will not be paid because cash is reserved for the new plant in Ostrava."), PageBreak(),
               H2("Installed base"), P("Table 2: Robots installed and uptime by site"), t2, PageBreak(), H2("Service quality"), P("Complaints fell in every quarter after the spare parts programme started."), RI(buf, 400, 187), P("Figure 1: Customer complaints per quarter in 2024"),
               NextPageTemplate("two"), PageBreak(), H2("Supply chain"), *[P(filler[i % 4]) for i in range(14)], P("The sole supplier of laser scanners is Optivance, a company based in Graz."), *[P(filler[(i + 1) % 4]) for i in range(13)], H2("Research"), P("Research spending reached 19.2 million euros. The largest project, code name Juniper, develops a robot arm for mixed pallets and is headed by Elif Aydin."), *[P(filler[i % 4]) for i in range(6)]])


def scanned():
    """An image-only PDF: slightly rotated, noisy, with a ruled table."""
    im = Image.new("RGB", (1654, 2339), "white")
    d, f, fb = ImageDraw.Draw(im), font(34), font(36, True)
    d.text((150, 150), "Maintenance Inspection Record", fill="black", font=font(64, True))
    y = 290
    for ln in ["Inspection date: 14 November 2024. Location: Porto depot.", "The inspection was carried out by Beatriz Nogueira on behalf of Team Heron.", "Unit HX-350 number 0087 was found with a worn left drive belt.", "The belt must be replaced before 1 December 2024."]:
        d.text((150, y), ln, fill="black", font=f)
        y += 58
    d.text((150, 580), "Measured values", fill="black", font=font(50, True))
    rows = [["Component", "Measured", "Limit", "Result"], ["Brake pad thickness (mm)", "6.4", "4.0", "Pass"], ["Drive belt tension (N)", "212", "260", "Fail"], ["Battery resistance (mOhm)", "1.9", "2.5", "Pass"], ["Scanner range (m)", "29.5", "25.0", "Pass"]]
    xs, y0 = [150, 720, 980, 1220, 1480], 690
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            d.text((xs[c] + 16, y0 + r * 80 + 20), v, fill="black", font=fb if r == 0 else f)
    for r in range(len(rows) + 1):
        d.line([xs[0], y0 + r * 80, xs[-1], y0 + r * 80], fill="black", width=3)
    for x in xs:
        d.line([x, y0, x, y0 + len(rows) * 80], fill="black", width=3)
    d.text((150, 1180), "Remarks", fill="black", font=font(50, True))
    d.text((150, 1270), "The unit may operate at reduced speed until the belt is replaced.", fill="black", font=f)
    im = im.rotate(0.8, fillcolor="white", resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.7))
    px = im.load()
    for _ in range(15000):
        px[random.randrange(1654), random.randrange(2339)] = (random.randrange(60, 200),) * 3
    im.save(OUT / "inspection_scan.pdf", "PDF", resolution=200)


def notice():
    im = Image.new("RGB", (1200, 700), "white")
    d = ImageDraw.Draw(im)
    d.text((60, 50), "Charging Room Rules", fill="black", font=font(60, True))
    for i, ln in enumerate(["Maximum room temperature: 28 degrees Celsius.", "Keep two metres distance from charging units.", "Report leaks to extension 5512 immediately.", "Only trained staff may enter after 20:00."]):
        d.text((60, 180 + i * 90), ln, fill="black", font=font(38))
    im.save(OUT / "charging_room_notice.png")


def word():
    import docx
    d = docx.Document()
    d.add_heading("Supplier Agreement Summary", 0)
    d.add_heading("Parties", 1)
    d.add_paragraph("This agreement is between Meridian Robotics and Optivance. It was signed on 3 June 2024 by Priya Raman and Stefan Gruber.")
    d.add_heading("Delivery terms", 1)
    d.add_paragraph("Optivance delivers laser scanners within 21 days of an order. Late deliveries are charged at 0.5 percent of the order value per day, up to 8 percent.")
    d.add_paragraph("Table 1: Price list by volume")
    t = d.add_table(rows=5, cols=3, style="Table Grid")
    for r, row in enumerate([["Order quantity", "Model LX-10 (EUR)", "Model LX-20 (EUR)"], ["1 to 49 units", "840", "1,290"], ["50 to 199 units", "795", "1,210"], ["200 units and more", "720", "1,105"], ["Express surcharge", "65", ""]]):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    t.cell(4, 1).merge(t.cell(4, 2))
    d.add_heading("Termination", 1)
    d.add_paragraph("Either party may end the agreement with 90 days written notice. Confidentiality duties continue for three years after termination.")
    d.save(OUT / "supplier_agreement.docx")


def excel():
    import openpyxl
    wb = openpyxl.Workbook()
    w = wb.active
    w.title = "Inventory"
    w["A1"] = "Spare parts inventory, January 2025"
    w.merge_cells("A1:E1")
    w.append([])
    w.append(["Part number", "Description", "Stock", "Reorder level", "Unit cost (EUR)"])
    for r in [["MR-1001", "Drive belt", 34, 20, 48.5], ["MR-1002", "Lidar lens", 12, 15, 132], ["MR-1003", "Wheel encoder", 57, 25, 76.25], ["MR-1004", "Battery contactor", 8, 10, 210], ["MR-1005", "Bumper strip", 140, 40, 12.9]]:
        w.append(r)
    b = wb.create_sheet("Training")
    for r in [["Course", "Month", "Attendees", "Pass rate"], ["Forklift safety", "February", 24, 0.96], ["Battery handling", "April", 18, 0.89], ["Fleet software basics", "June", 31, 1], ["Advanced diagnostics", "September", 9, 0.78]]:
        b.append(r)
    for c in b["D"][1:]:
        c.number_format = "0%"
    wb.save(OUT / "operations_workbook.xlsx")


def slides():
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    p = Presentation()
    for title, body in [("Project Juniper Status", ["The gripper prototype picks 620 cases per hour.", "The target for launch is 900 cases per hour.", "Pilot customer: Brightmart, starting in May 2025."]), ("Risks", ["The main risk is the delayed vacuum pump from Kestler AG.", "A second source is being qualified in Turin."])]:
        s = p.slides.add_slide(p.slide_layouts[1])
        s.shapes.title.text, tf = title, s.placeholders[1].text_frame
        tf.text = body[0]
        for b in body[1:]:
            tf.add_paragraph().text = b
    p.slides[1].notes_slide.notes_text_frame.text = "The pump delay is expected to last six weeks."
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "Budget"
    cd = CategoryChartData()
    cd.categories = ["Hardware", "Software", "Testing"]
    cd.add_series("Planned (EUR k)", (900, 650, 240))
    cd.add_series("Spent (EUR k)", (780, 710, 95))
    ch = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(7), Inches(4), cd).chart
    ch.has_title = True
    ch.chart_title.text_frame.text = "Juniper budget by area"
    p.save(OUT / "juniper_status.pptx")


def texts():
    w = lambda n, t: (OUT / n).write_text(t, encoding="utf-8", newline="\n")
    # contradicts products.md (payload) and support.md (warranty)
    w("hx200_datasheet_old.md", "# HX-200 Datasheet, Revision A\n## Specifications\nThe HX-200 is an autonomous pallet mover with a rated payload of 1,000 kg and a top speed of 1.5 metres per second.\n\nThe noise level is 62 decibels at full speed.\n## Notes\nHardware is covered for 12 months from delivery.\n")
    w("fleet_client.py", '"""Client for the Atlas Fleet Manager API."""\nimport time\n\nDEFAULT_TIMEOUT = 15\n\n\ndef backoff_delay(attempt, base=0.5, limit=30):\n    """Exponential backoff in seconds, capped at limit."""\n    return min(base * 2 ** attempt, limit)\n\n\nclass FleetClient:\n    """Sends jobs to robots."""\n\n    def __init__(self, url, token):\n        self.url = url\n        self.token = token\n\n    def assign_job(self, robot_id, job, priority=5):\n        """Queue a job for one robot. Priority runs from 1 (urgent) to 9."""\n        return self._post(f"/robots/{robot_id}/jobs", {"job": job, "priority": priority})\n')
    w("robot_config.json", json.dumps({"fleet": {"heartbeat_seconds": 12, "map_max_age_minutes": 15}, "robots": [{"id": "R-201", "model": "HX-200", "site": "Oslo", "battery_cycles": 412}, {"id": "R-202", "model": "HX-200", "site": "Basel", "battery_cycles": 97}, {"id": "R-350", "model": "HX-350", "site": "Tampere", "battery_cycles": 655}]}, indent=1))
    w("energy_use.csv", "Month,Rotterdam (kWh),Brno (kWh),Lisbon (kWh)\nJanuary,18200,42100,9100\nFebruary,17100,40800,8700\nMarch,16400,43900,8200\nApril,14900,41200,7600\n")
    w("release_notes.html", "<html><head><title>Atlas Release Notes</title></head><body><nav>Home</nav><h1>Atlas Release Notes</h1><h2>Version 7.2</h2><p>Released on 4 March 2025. Adds zone reservations and fixes a memory leak in the map service.</p><h2>Version 7.1</h2><p>Released on 14 January 2025. Single sign-on now supports SAML.</p><table><caption>Supported browsers</caption><tr><th>Browser</th><th>Minimum version</th></tr><tr><td>Chrome</td><td>118</td></tr><tr><td>Firefox</td><td>121</td></tr></table></body></html>")
    w("contacts.xml", '<?xml version="1.0"?><directory><site name="Rotterdam"><person><name>Joost Bakker</name><role>Facility manager</role><phone>2210</phone></person><person><name>Aisha Diallo</name><role>Payroll officer</role><phone>2244</phone></person></site></directory>')
    w("sensor_events.jsonl", "\n".join(json.dumps(x) for x in [{"event": "EV-901", "robot": "R-201", "type": "lidar blocked", "minutes_down": 6}, {"event": "EV-902", "robot": "R-350", "type": "wheel slip", "minutes_down": 21}, {"event": "EV-903", "robot": "R-202", "type": "low battery", "minutes_down": 44}]))
    # distractors: same vocabulary, different subjects, so that ranking matters
    topics = [("Forklift Fleet Handbook", "forklift", "Nordic Lift"), ("Conveyor Belt Operations", "conveyor", "BeltWorks"), ("Drone Survey Programme", "drone", "SkyGauge"), ("Cleaning Robot Rollout", "cleaning robot", "Pristina")]
    for t, n, c in topics:
        v = lambda a, b: random.randint(a, b)
        w(t.lower().replace(" ", "_") + ".md", f"""# {t}
## Background
{c} supplies every {n} used by the contractor at the airport terminal. The framework contract started in {v(2015, 2019)} and is renewed each spring.
## Charging
Each {n} is charged overnight. A full charge takes {v(3, 9)} hours and lasts for about {v(5, 12)} hours of work. Chargers are switched off when the hall is hotter than {v(35, 45)} degrees.
## Service
Faults are reported to the {c} hotline. An engineer arrives within {v(2, 9)} hours on weekdays. Spare wheels and filters are paid for by the contractor.
## Safety
Operators of a {n} need a licence that is renewed every {v(2, 6)} years. Nobody may stand within {v(2, 6)} metres while the {n} is moving, and each one stops when its front sensor is covered.
## Costs
Renting one {n} costs {v(200, 900)} euros per month. The deposit is returned after the final inspection.
## Leave and shifts
Drivers work in {v(2, 4)} shifts. Holiday requests must reach the shift lead {v(2, 6)} weeks in advance.
""")


C = lambda split, type_, q, evidence, answer=None, **k: {"split": split, "type": type_, "q": q, "evidence": evidence, "answer": answer, **k}
E = lambda doc, *contains: {"doc": doc, "contains": list(contains)}


def questions():
    old = json.loads((OUT.parent / "eval.json").read_text(encoding="utf-8"))
    ans = ["battery contactor", "ISO 3691-4", "TLS certificate", "3,500 kg", "wip", "Northgate Capital", "20 weeks", "300 milliseconds", "30 days", "600", "20 days", "five percent", "excluded", "15 minutes", "Marta Kowalczyk", "Daniel Osei", "Freya Lindqvist", "Jonas Meyer", "Brno", "Hana Sato", "Portugal", "autonomy research"]
    docs = ["Support", "Safety", "Incidents", "Products", "Support", "Company", "Policies", "Safety", "Architecture", "Architecture", "Policies", "Architecture", "Support", "Support"]
    multi = [("Products", "Teams"), ("Products", "Teams"), ("Incidents", "Customers"), ("Incidents", "Customers"), ("Architecture", "Teams"), ("Products", "Teams"), ("Incidents", "Customers"), ("Teams", "Company")]
    out = []
    for i, c in enumerate(old):
        d = (docs[i],) if i < 14 else multi[i - 14] if i < 22 else ()
        out.append(C("phase1", c["type"], c["q"], [E(x, e) for x, e in zip(d, c["evidence"])], ans[i] if i < 22 else None))
    A, S, W, X, J = "annual_report_2024", "inspection_scan", "supplier_agreement", "operations_workbook", "juniper_status"
    out += [
        C("dev", "table", "What was the 2024 revenue of heavy haulers?", [E(A, "Heavy haulers", "31.0")], "31.0"), C("test", "table", "What was the 2023 operating margin of software subscriptions?", [E(A, "Software subscriptions", "34.0%")], "34.0%"),
        C("test", "table", "Which segment had the highest 2024 revenue?", [E(A, "Pallet movers", "74.9")], "Pallet movers"), C("dev", "table", "Which segment had the lowest 2024 operating margin?", [E(A, "Shelf scanners", "-8.2%")], "Shelf scanners"),
        C("test", "table", "What is the difference in 2024 revenue between pallet movers and shelf scanners?", [E(A, "Pallet movers", "74.9", "12.1")], "62.8"), C("test", "multi-page table", "How many robots are installed at Lyon North?", [E(A, "Lyon North", "73")], "73"),
        C("dev", "multi-page table", "What is the uptime at Malmo Central?", [E(A, "Malmo Central", "91.7")], "91.7"), C("test", "multi-page table", "Which site has the lowest uptime?", [E(A, "Malmo Central", "91.7")], "Malmo Central"),
        C("dev", "document", "How many people did the company employ at the end of 2024?", [E(A, "412 people")], "412"), C("test", "document", "Why will no dividend be paid?", [E(A, "dividend will not be paid")], "Ostrava"),
        C("test", "document", "Who is the sole supplier of laser scanners?", [E(A, "Optivance, a company based in Graz")], "Optivance"), C("dev", "document", "How much was spent on research?", [E(A, "19.2 million euros")], "19.2 million"),
        C("test", "image", "How many customer complaints were there in Q4?", [E(A, "Customer complaints", "16")], "16"),
        C("dev", "scanned", "Who carried out the inspection at the Porto depot?", [E(S, "Beatriz Nogueira")], "Beatriz Nogueira"), C("test", "scanned", "When must the worn belt be replaced?", [E(S, "1 December 2024")], "1 December 2024"),
        C("test", "scanned table", "What was the measured drive belt tension?", [E(S, "Drive belt tension", "212")], "212"), C("dev", "scanned table", "What is the limit for battery resistance?", [E(S, "Battery resistance", "2.5")], "2.5"),
        C("test", "image", "What is the maximum temperature in the charging room?", [E("charging_room_notice", "28 degrees")], "28"), C("dev", "image", "Which extension should leaks be reported to?", [E("charging_room_notice", "5512")], "5512"),
        C("test", "document", "How much notice is needed to end the Optivance agreement?", [E(W, "90 days written notice")], "90 days"), C("dev", "table", "What is the price of Model LX-20 for 50 to 199 units?", [E(W, "50 to 199 units", "1,210")], "1,210"),
        C("test", "table", "What is the price of Model LX-10 for 200 units and more?", [E(W, "200 units and more", "720")], "720"), C("test", "table", "How many MR-1004 are in stock?", [E(X, "MR-1004", "8")], "8"),
        C("dev", "table", "What is the unit cost of the wheel encoder?", [E(X, "Wheel encoder", "76.25")], "76.25"), C("test", "table", "Which course had the lowest pass rate?", [E(X, "Advanced diagnostics", "78%")], "Advanced diagnostics"),
        C("dev", "table", "What is the average number of attendees across courses?", [E(X, "Forklift safety", "24")], "20.5"), C("test", "document", "How many cases per hour does the gripper prototype pick?", [E(J, "620 cases per hour")], "620"),
        C("dev", "document", "How long is the vacuum pump delay expected to last?", [E(J, "six weeks")], "six weeks"), C("test", "table", "How much was spent on software in the Juniper budget?", [E(J, "Software", "710")], "710"),
        C("test", "table", "What was the total energy use in Brno?", [E("energy_use", "42100", "41200")], "168,000"), C("dev", "table", "How much energy did Lisbon use in March?", [E("energy_use", "March", "8200")], "8200"),
        C("test", "code", "What is the default job priority in assign_job?", [E("fleet_client.py", "priority=5")], "5"), C("dev", "code", "What is the maximum delay in backoff_delay?", [E("fleet_client.py", "limit=30")], "30"),
        C("test", "data", "How many battery cycles does robot R-350 have?", [E("robot_config", "R-350", "655")], "655"), C("dev", "data", "What is the heartbeat interval of the fleet?", [E("robot_config", "heartbeat_seconds: 12")], "12"),
        C("test", "data", "How many minutes down did EV-902 cause?", [E("sensor_events", "EV-902", "21")], "21"), C("test", "data", "What is the phone number of Aisha Diallo?", [E("contacts", "Aisha Diallo", "2244")], "2244"),
        C("dev", "document", "When was Atlas version 7.2 released?", [E("Atlas Release Notes", "4 March 2025")], "4 March 2025"), C("test", "table", "What is the minimum version of Firefox?", [E("Atlas Release Notes", "Firefox", "121")], "121"),
        C("test", "multi-hop", "Where is the company that supplies laser scanners based?", [E(A, "Optivance, a company based in Graz")], "Graz"), C("dev", "multi-hop", "Who leads the team that Beatriz Nogueira did the inspection for?", [E(S, "on behalf of Team Heron"), E("Teams", "Luca Ferri leads it")], "Luca Ferri"),
        C("test", "multi-hop", "In which country is the pilot customer of project Juniper located?", [E(J, "Pilot customer: Brightmart"), E("Customers", "grocery chain in Portugal")], "Portugal"), C("test", "multi-hop", "Who leads the team that retrained the detector after INC-4560?", [E("Incidents", "Team Wren retrained"), E("Teams", "Its lead is Daniel Osei")], "Daniel Osei"),
        C("dev", "conflict", "What is the rated payload of the HX-200?", [E("Products", "1,200 kg"), E("hx200_datasheet_old", "1,000 kg")], "kg", conflict=True), C("test", "conflict", "How long is hardware covered from delivery?", [E("Support", "24 months from delivery"), E("hx200_datasheet_old", "12 months from delivery")], "months", conflict=True),
        C("test", "conflict", "What is the top speed of the HX-200?", [E("Products", "1.8 metres per second"), E("hx200_datasheet_old", "1.5 metres per second")], "metres per second", conflict=True),
        C("dev", "unanswerable", "What does error E-512 mean?", []), C("test", "unanswerable", "What caused INC-4999?", []), C("test", "unanswerable", "What is the payload of the HX-900?", []), C("dev", "unanswerable", "What was the 2022 revenue of heavy haulers?", []),
        C("test", "unanswerable", "What was the 2024 revenue of drones?", []), C("test", "unanswerable", "Who is the chief financial officer?", []), C("dev", "unanswerable", "What is the salary of Hana Sato?", []), C("test", "unanswerable", "When was Team Wren founded?", []),
        C("test", "unanswerable", "How many robots are installed at Lisbon Airport?", []), C("dev", "unanswerable", "What is the wifi password in Rotterdam?", []), C("test", "unanswerable", "What colour is the HX-350?", [])]
    # added after a review found "What is the price of X" answered with X's weight: the thing is known, the property is not
    out += [C("dev", "near-miss", q, []) for q in ["What is the weight of the HX-350?", "What is the price of Pico?", "When was Pico released?", "Who designed the Atlas logo?", "What is the height of the HX-200?", "What is the phone number of Freya Lindqvist?",
            "How much does a Brightmart contract cost?", "What is the budget of Team Falcon?", "How old is Marta Kowalczyk?", "What colour is Pico?", "What temperature can the HX-200 operate in?", "How many people work in Lisbon?", "What is the payload of Pico?", "When did Hana Sato join the company?",
            "What is the serial number of the HX-200?", "What percentage of tickets are Severity 1?"]]
    P = "Products"
    out += [C("dev", "comparison", "Which carries more, the HX-200 or the HX-350, and by how much?", [E(P, "payload of 1,200 kg"), E(P, "carries up to 3,500 kg")], "HX-350", conflict=True),
            C("dev", "comparison", "Which runs longer per charge, the HX-200 or Pico?", [E(P, "about ten hours per charge"), E(P, "Pico runs for six hours")], "HX-200"),
            C("dev", "comparison", "Which is cheaper, the HX-200 or the HX-350?", [])]
    (OUT / "questions.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
    return out


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(encoding="utf-8")
    for f in (annual_report, scanned, notice, word, excel, slides, texts):
        f()
    q = questions()
    print(len(list(OUT.iterdir())), "files,", len(q), "questions")
