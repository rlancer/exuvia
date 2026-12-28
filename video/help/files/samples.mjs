/**
 * The files the video drops, made as it is recorded: three supplier contracts,
 * a lease that is a scan (a picture of a page, with no text in it) and a
 * workbook of freight rates with three sheets. Every company and figure in
 * them is invented.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const STYLE = `<style>
  body { margin: 0; font: 11.5pt/1.65 Georgia, "Liberation Serif", serif; color: #1a1a1a }
  section { break-after: page; padding: 6mm 4mm }
  h1 { font-size: 21pt; margin: 0 0 2mm } h2 { font-size: 13pt; margin: 8mm 0 1mm } p { margin: 0 0 3mm }
</style>`;

const contract = ({ name, what, start, due, late, notice, home }) => `${STYLE}
<section><h1>${name}</h1><p>${what}</p>
<p>This agreement is made between ${name}, ${home} (the Carrier) and Lindqvist Homeware (the Customer), and takes effect on ${start}.</p>
<h2>1. Services</h2><p>The Carrier collects, carries and delivers the Customer's goods on the lanes listed in the rate sheet, which forms part of this agreement.</p>
<h2>2. Payment</h2><p>Invoices are due ${due} days from the date of the invoice. Late payment bears interest of ${late} percent a month.</p></section>
<section><h2>3. Liability</h2><p>The Carrier is liable for loss of or damage to the goods from collection until delivery, up to EUR 2,000,000 for each event.</p>
<h2>4. Termination</h2><p>Either party may end this agreement by giving ${notice} days of written notice to the other.</p>
<h2>5. Governing law</h2><p>This agreement is governed by the law of the country in which the Carrier has its registered office.</p></section>`;

const NORRVIK = { name: "Norrvik Freight", home: "Gothenburg", what: "Road and rail carriage agreement", start: "1 January 2027", due: "thirty", late: "1.0", notice: "sixty" };
const CONTRACTS = {
  "Halden Shipping.pdf": { name: "Halden Shipping", home: "Oslo", what: "Short sea carriage agreement", start: "1 January 2027", due: "forty-five", late: "0.8", notice: "thirty" },
  "Norrvik Freight.pdf": NORRVIK,
  "Osterlund Cold Chain.pdf": { name: "Osterlund Cold Chain", home: "Aarhus", what: "Refrigerated carriage agreement", start: "1 March 2027", due: "fourteen", late: "1.5", notice: "one hundred and eighty" },
};

/** Writes the files into `dir`/contracts, and the same folder a month later into `dir`/later; returns both folders. */
export async function makeSamples(browser, dir) {
  const first = path.join(dir, "contracts");
  const later = path.join(dir, "later", "contracts");
  fs.mkdirSync(first, { recursive: true });
  const page = await browser.newPage({ viewport: { width: 794, height: 1123 } });
  const pdf = async (file, html) => {
    await page.setContent(html);
    await page.pdf({ path: file, format: "A4", margin: { top: "18mm", bottom: "18mm", left: "20mm", right: "20mm" } });
  };
  for (const [file, terms] of Object.entries(CONTRACTS)) await pdf(path.join(first, file), contract(terms));
  // A scan: the page as a picture, a little crooked, as it comes out of the machine.
  await page.setContent(`${STYLE}<div style="padding:22mm 20mm;transform:rotate(-.6deg)"><h1>Warehouse lease</h1><p>Kaje 14, Port of Aarhus</p><p>The Landlord lets to Lindqvist Homeware the warehouse at Kaje 14 for five years from 1 February 2024, at a rent of EUR 4,150 a month.</p><h2>1. Use</h2><p>The premises are used for the storage of household goods only.</p></div>`);
  const picture = (await page.screenshot({ type: "jpeg", quality: 60 })).toString("base64");
  await page.setContent(`<style>body{margin:0}img{width:100%;display:block}</style><img src="data:image/jpeg;base64,${picture}">`);
  await page.pdf({ path: path.join(first, "Warehouse lease.pdf"), format: "A4", pageRanges: "1" });
  execFileSync("uv", ["run", "--no-project", "--with", "openpyxl", "python", path.join(import.meta.dirname, "workbook.py"), path.join(first, "Freight rates 2027.xlsx")], { stdio: "ignore" });
  fs.cpSync(first, later, { recursive: true });
  await pdf(path.join(later, "Norrvik Freight.pdf"), contract({ ...NORRVIK, what: "Road and rail carriage agreement, as amended on 1 February 2027", notice: "ninety" }));
  await page.close();
  return { first, later };
}
