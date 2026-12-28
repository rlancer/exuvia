"""The freight rates workbook of the video: `python workbook.py <file.xlsx>`. The carriers and the rates are invented."""
import datetime as dt
import sys

from openpyxl import Workbook
from openpyxl.styles import Font

LANES = [("Hamburg", "Oslo", 410), ("Hamburg", "Gothenburg", 465), ("Hamburg", "Aarhus", 320), ("Rotterdam", "Tallinn", 575), ("Rotterdam", "Gdansk", 505)]
CARRIERS = [("Halden Shipping", 1.0), ("Norrvik Freight", 1.06), ("Osterlund Cold Chain", 1.31)]
START = dt.date(2027, 1, 1)

book = Workbook()
road = book.active
road.title = "Road"
road.append(["From", "To", "Carrier", "Rate EUR", "Transit days", "Valid from"])
sea = book.create_sheet("Sea")
sea.append(["From", "To", "Carrier", "20 ft EUR", "40 ft EUR", "Sails", "Valid from"])
extra = book.create_sheet("Surcharges")
extra.append(["Carrier", "Surcharge", "Percent"])
for i, (a, b, base) in enumerate(LANES):
    for name, by in CARRIERS:
        road.append([a, b, name, round(base * by), 2 + i % 3, START])
    for name, by in CARRIERS[:2]:
        sea.append([a, b, name, round(base * by * 1.9), round(base * by * 3.1), ("Tuesday", "Friday")[i % 2], START])
for name, by in CARRIERS:
    extra.append([name, "Fuel", round(6.5 * by, 1)])
    extra.append([name, "Weekend", round(12 * by, 1)])
for sheet in book:
    for cell in sheet[1]:
        cell.font = Font(bold=True)
book.save(sys.argv[1])
