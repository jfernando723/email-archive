"""A made-up family's mail, to look at the page with and to test on. Nobody in it exists.

    python3 tests/samples.py OUTDIR

makes OUTDIR/exports with what Google, Apple and Mail on a Mac would have given them:

    alex@example.com/takeout-20261201T080000Z-001.zip and -002.zip    a first full export, in two parts
    alex@example.com/takeout-20261220T080000Z-001.zip                 a second one, after a purge: some of it again
    sam@example.com/takeout-20261202T090000Z-001.zip
    family@icloud.example/iCloud Mail Part 1 of 1.zip                 .eml files in folders
    family@icloud.example/Old Family Mail.mbox/mbox                   from Mail on a Mac
"""

import io
import itertools
import os
import random
import re
import sys
import time
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid

ALEX, SAM = ("Alex Marlow", "alex@example.com"), ("Sam Marlow", "sam@example.com")
FAMILY = ("The Marlows", "family@icloud.example")
FRIENDS = [("Priya Nair", "priya@example.net"), ("Tom Okafor", "tom.okafor@example.org"), ("Grandma June", "june.marlow@example.net"),
           ("Lucía Fernández", "lucia@es.example"), ("Ben Hart", "ben.hart@example.org"), ("Noor Haddad", "noor@example.net"),
           ("Uncle Ray", "ray.marlow@example.com"), ("Mei Tanaka", "mei@jp.example")]


# ------------------------------------------------------------------------ attachments ---

def pdf(*lines):
    text = b"".join(b"BT /F1 %d Tf 60 %d Td (%s) Tj ET\n" % (18 if n == 0 else 11, 760 - n * 22, re.sub(rb"([()\\])", rb"\\\1", x.encode("latin-1", "replace")))
                    for n, x in enumerate(lines))
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, places = b"%PDF-1.4\n", []
    for n, x in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, x)
    at = len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % at


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(zipfile.ZipInfo(name, (2015, 1, 1, 0, 0, 0)), text)
    return b.getvalue()


def docx(*lines):
    body = "".join(f"<w:p><w:r><w:t>{x}</w:t></w:r></w:p>" for x in lines)
    return zipped({"[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
                   "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
                   "word/document.xml": f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'})


def xlsx(*words):
    return zipped({"xl/sharedStrings.xml": "<sst>" + "".join(f"<si><t>{w}</t></si>" for w in words) + "</sst>", "xl/workbook.xml": "<workbook/>"})


def picture(seed, w=640, h=420):
    """A small landscape: a sky, a sun and hills."""
    r = random.Random(seed)
    sky, low, hill = [(r.randint(90, 160), r.randint(150, 200), r.randint(210, 250)), (r.randint(230, 255), r.randint(170, 210), r.randint(120, 180)),
                      (r.randint(30, 70), r.randint(80, 130), r.randint(50, 90))]
    sx, sy, sr = r.randint(w // 8, w - w // 8), r.randint(h // 7, h * 3 // 7), r.randint(h // 17 + 1, h // 9 + 1)
    ridge, y = [], h * 0.62
    slope = 0.0
    for _ in range(w):
        slope = max(-1.2, min(1.2, slope + r.uniform(-0.12, 0.12)))
        y = max(h * 0.4, min(h * 0.85, y + slope))
        ridge.append(int(y))
    rows = bytearray()
    for yy in range(h):
        t = min(1, yy / (h * 0.7))
        row = bytearray(bytes(int(a + (b - a) * t) for a, b in zip(sky, low)) * w)
        half = int(max(0, sr * sr - (yy - sy) ** 2) ** 0.5)
        if half:
            row[(sx - half) * 3:(sx + half) * 3] = b"\xff\xf4\xc8" * (2 * half)
        ground = bytes(max(0, c - (yy - min(ridge)) // 8) for c in hill)
        x = 0
        for below, run in itertools.groupby(ridge, lambda top: yy > top):
            n = len(list(run))
            if below:
                row[x * 3:(x + n) * 3] = ground * n
            x += n
        rows += b"\0" + row

    def chunk(kind, data):
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"\x08\x02\0\0\0") + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b"")


# ----------------------------------------------------------------------------- emails ---

class Box:
    """Collects one person's mail as (labels, date, bytes)."""

    def __init__(self, me, seed):
        self.me, self.rng, self.mails = me, random.Random(seed), []

    def mail(self, who, subject, text, when, labels, page=None, to=None, cc=None, files=(), inline=(), answers=None, headers=()):
        m = EmailMessage()
        mine = who == self.me
        if not mine:
            m["Delivered-To"] = self.me[1]
            m["Received"] = f"by 10.1.{self.rng.randint(1, 250)}.{self.rng.randint(1, 250)} with SMTP id x{self.rng.getrandbits(40):x}; {format_datetime(when + timedelta(seconds=4))}"
        m["Message-ID"] = f"<{self.rng.getrandbits(80):x}@{who[1].split('@')[1]}>"
        m["Date"] = format_datetime(when)
        m["From"] = f"{who[0]} <{who[1]}>"
        m["To"] = ", ".join(f"{n} <{a}>" for n, a in (to or [self.me]))
        if cc:
            m["Cc"] = ", ".join(f"{n} <{a}>" for n, a in cc)
        m["Subject"] = subject
        if answers:
            m["In-Reply-To"], m["References"] = answers[-1], " ".join(answers)
        for name, value in headers:
            m[name] = value
        m.set_content(text)
        if page:
            m.add_alternative(page, subtype="html")
            for cid, data in inline:
                m.get_payload()[1].add_related(data, maintype="image", subtype="png", cid=f"<{cid}>", filename=f"{cid.split('@')[0]}.png", disposition="inline")
        for name, kind, data in files:
            a, b = kind.split("/")
            m.add_attachment(data, maintype=a, subtype=b, filename=name)
        self.mails.append((labels, when, m.as_bytes()))
        return m["Message-ID"]


def talk(box, start, subject, lines, labels, files=None):
    """A conversation: (who, text) one after the other, each quoting the one before."""
    ids, last, when = [], None, start
    others = [w for w, _ in lines if w != box.me] or [box.me]
    for n, (who, text) in enumerate(lines):
        body = text + f"\n\n{who[0].split()[0]}\n"
        if last:
            body += f"\nOn {last[1]:%a, %d %b %Y at %H:%M}, {last[0][0]} wrote:\n" + "\n".join("> " + x for x in last[2].split("\n"))
        ids.append(box.mail(who, ("Re: " if n else "") + subject, body, when, ["Sent"] if who == box.me else labels, to=[others[0]] if who == box.me else None,
                            answers=ids[:] if ids else None, files=files.get(n, ()) if files else ()))
        last = (who, when, text)
        when += timedelta(minutes=box.rng.randint(12, 1300))


def newsletter(name, colour, title, items, base):
    cells = "".join(f'<tr><td style="padding:16px 24px;border-top:1px solid #eee"><h3 style="margin:0 0 6px;color:{colour}">{t}</h3>'
                    f'<p style="margin:0;color:#444">{x}</p><p><a href="https://{base}/read/{n}" style="color:{colour}">Read more</a></p></td></tr>' for n, (t, x) in enumerate(items))
    return (f'<html><head><style>.w{{width:600px}} a{{text-decoration:none}}</style></head><body bgcolor="#f2f2f2"><div style="display:none">{title}</div>'
            f'<center><table class="w" cellpadding="0" cellspacing="0" bgcolor="#ffffff" style="font-family:Arial"><tr><td bgcolor="{colour}" style="padding:22px 24px;color:#fff;font-size:24px">{name}</td></tr>'
            f'<tr><td><img src="https://{base}/top.jpg" width="600" height="160" alt="{title}"></td></tr>{cells}'
            f'<tr><td style="padding:16px 24px;color:#999;font-size:12px">You get this because you signed up at {name}. <a href="https://{base}/off">Unsubscribe</a>'
            f'<img src="https://{base}/open.gif?id=1" width="1" height="1"></td></tr></table></center></body></html>')


def receipt(shop, colour, number, rows, total, when):
    lines = "".join(f'<tr><td style="padding:8px 0">{n}</td><td align="right">{p}</td></tr>' for n, p in rows)
    return (f'<html><body style="font-family:Helvetica,Arial,sans-serif;color:#222"><table width="560" align="center"><tr><td><img src="cid:logo@shop" width="44" height="30"> '
            f'<b style="font-size:20px;color:{colour}">{shop}</b><p>Thank you for your order <b>{number}</b> of {when:%d %B %Y}.</p><table width="100%" style="border-top:2px solid {colour}">{lines}'
            f'<tr><td style="border-top:1px solid #ccc;padding:10px 0"><b>Total</b></td><td align="right" style="border-top:1px solid #ccc"><b>{total}</b></td></tr></table>'
            f'<p style="color:#777">Your invoice is attached.</p></td></tr></table></body></html>')


def life(me, seed, years=range(2009, 2027)):
    random.seed(seed)                                                # Python draws the boundaries between the parts of an email from here
    box, r = Box(me, seed), random.Random(seed + 1)

    def on(y, m=None, d=None, h=None):
        return datetime(y, min(m or r.randint(1, 12), 11 if y == 2026 else 12), d or r.randint(1, 28), h or r.randint(6, 22), r.randint(0, 59), r.randint(0, 59), tzinfo=timezone(timedelta(hours=r.choice([-8, -5, 0, 1]))))
    places = ["Lisbon", "Oslo", "Kyoto", "Halifax", "Naples", "Galway", "Porto", "Bergen", "Valencia", "Quebec"]
    for y in years:
        f = FRIENDS[:]
        r.shuffle(f)
        talk(box, on(y, 2), "Dinner on Friday", [(f[0], "Are you two free on Friday? We found that little place by the harbour with the blue door.\nThey only take cash, just so you know."),
             (me, "Yes! We would love to. Shall we say half past seven?"), (f[0], "Perfect. I booked a table for four at 19:30.")], ["Inbox", "Important", "Opened"])
        talk(box, on(y, 5), f"The bicycle in the garage ({y})", [(me, "I finally cleared out the garage. Do you still want the green bicycle?"), (f[1], "Oh yes please! I can come by with the van on Saturday morning.")], ["Inbox", "Opened"])
        place = r.choice(places)
        code = "".join(r.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
        when = on(y, r.randint(3, 6))
        box.mail(("Northwind Air", "bookings@northwind-air.example"), f"Your booking {code}: {place}", f"Your flight to {place} is booked.\n\nBooking code: {code}\nPassengers: 2\n\nThe tickets are attached.", when,
                 ["Inbox", "Travel", "Opened"], files=[(f"Tickets {code}.pdf", "application/pdf", pdf(f"Northwind Air - {place}", f"Booking code {code}", f"Passenger 1: {me[0]}", "Seat 14A, window", "Please be at the gate 40 minutes before departure."))])
        pics = [(f"IMG_{r.randint(1000, 9999)}.png", "image/png", picture(seed * 1000 + y * 10 + k)) for k in range(r.choice([1, 2, 3]))]
        box.mail(f[2], f"Photos from {place}", f"Here are the ones I promised. The last evening was the best of the whole trip.\n\n{f[2][0].split()[0]}", when + timedelta(days=60),
                 ["Inbox", "Family", "Starred", "Opened"] if f[2][0] in ("Grandma June", "Uncle Ray") else ["Inbox", "Opened"], files=pics)
        for shop, colour, rows in (("Harbour Books", "#7a3b2e", [("The Lighthouse Keeper, hardcover", "24.00"), ("Atlas of Small Islands", "38.50")]),
                                   ("Fern &amp; Kettle", "#2d6a4f", [("Teapot, stoneware, 1.2 l", "46.00"), ("Loose tea, 250 g", "12.90")]),
                                   ("Cobble Cycles", "#1d4e89", [("Inner tube 28 inch", "7.50"), ("Brake pads, pair", "14.20"), ("Fitting", "20.00")])):
            when, number = on(y), f"{shop[:2].upper()}-{y}-{r.randint(10000, 99999)}"
            total = f"{sum(float(p) for _, p in rows):.2f}"
            plain_name = shop.replace("&amp;", "&")
            box.mail((plain_name, "orders@" + re.sub(r"[^a-z]", "", plain_name.lower()) + ".example"), f"Your order {number}", f"Thank you for your order {number}.\nTotal: {total}\n\nYour invoice is attached.", when,
                     ["Inbox", "Receipts", "Category Updates"], page=receipt(shop, colour, number, rows, total, when), inline=[("logo@shop", picture(len(shop), 44, 30))],
                     files=[(f"Invoice {number}.pdf", "application/pdf", pdf(f"{plain_name} - Invoice", f"Number {number}", f"Date {when:%d %B %Y}", *(f"{n}   {p}" for n, p in rows), f"Total {total}", "Warranty: two years from the date above."))])
        for month in range(1, 13, 3):
            box.mail(("Harbour Electric", "bill@harbour-electric.example"), f"Your bill for {datetime(y, month, 1):%B %Y}", f"Your bill of {r.randint(38, 140)}.{r.randint(10, 99)} is ready. It will be collected on the 28th.\n\nHarbour Electric", on(y, month, 5, 7), ["Inbox", "Bills", "Category Updates"])
        for month in (1, 4, 7, 10):
            box.mail(("The Slow Kitchen", "hello@slowkitchen.example"), r.choice(["Three soups for cold days", "What to do with too many courgettes", "Bread without hurry", "A pie for Sunday", "Plums, plums, plums"]),
                     "To read this newsletter, open it in a program that shows pages.", on(y, month, None, 8), ["Inbox", "Category Promotions", "Unread"],
                     page=newsletter("The Slow Kitchen", "#a4442d", "This month in the kitchen", [("Three soups for cold days", "Leek and potato, roasted tomato, and the one my grandmother made with barley."), ("Ask Olga", "Why does my dough not rise? Patience, and a warmer corner."), ("From the shop", "The enamel pot is back.")], "slowkitchen.example"))
        talk(box, on(y, 9), "School play costumes", [(("Hill Lane School", "office@hilllane.example"), "Dear parents,\n\nThe play is on the last Thursday of the month. Please send a costume by Monday. The list is attached."),
             (me, "Thank you. We will send the owl costume tomorrow.")], ["Inbox", "School"], files={0: [("Costume list.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", docx("Costume list", "Owl: brown felt wings", "Fox: orange tail", "Moon: silver cardboard"))]})
        box.mail(("Marlow Family Calendar", "calendar@example.com"), f"Invitation: Grandma's birthday @ 14 June {y}", "You are invited to Grandma's birthday.\n\nWhere: her garden\nWhen: 14 June, 15:00", on(y, 6, 2), ["Inbox", "Family"],
                 files=[("invite.ics", "text/calendar", f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nDTSTART:{y}0614T150000Z\r\nSUMMARY:Grandma's birthday\r\nLOCATION:her garden\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n".encode())])
        box.mail(me, "Budget for next year", "Hello,\n\nhere is the sheet with the numbers we talked about. The roof is the big one.", on(y, 11), ["Sent"], to=[SAM if me == ALEX else ALEX], cc=[FRIENDS[6]],
                 files=[(f"Budget {y + 1}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", xlsx(f"Budget {y + 1}", "Roof repair", "Car insurance", "Piano lessons", "Holiday"))])
        box.mail(("Lucky Prize Centre", "winner@prizes.invalid"), "YOU HAVE WON!!!", "Click here to claim http://prizes.invalid/claim", on(y), ["Spam"])
    when = datetime(2015, 8, 9, 10, 30, tzinfo=timezone.utc)
    box.mail(("Mei Tanaka", "mei@jp.example"), "夏の写真 / Summer photos", "こんにちは!\n\n海の写真を送ります。The sea was very warm.\n\nMei", when, ["Inbox", "Opened"], files=[("海.png", "image/png", picture(77))])
    inner = EmailMessage()
    inner["From"], inner["To"], inner["Date"], inner["Subject"] = "Landlord Office <office@quayside.example>", f"{me[0]} <{me[1]}>", format_datetime(when - timedelta(days=400)), "Key for the cellar"
    inner.set_content("The spare key hangs behind the letterbox.\n\nQuayside Homes")
    m = EmailMessage()
    m["Message-ID"], m["Date"], m["From"], m["To"], m["Subject"] = make_msgid("fwd", "example.org"), format_datetime(when + timedelta(days=3)), "Ben Hart <ben.hart@example.org>", f"{me[0]} <{me[1]}>", "Fwd: Key for the cellar"
    m.set_content("Found it! See the mail attached.\n\nBen")
    m.add_attachment(inner)
    m.replace_header("Message-ID", f"<{seed}.fwd@example.org>")
    box.mails.append((["Inbox"], when + timedelta(days=3), m.as_bytes()))
    box.mail(("Tom Okafor", "tom.okafor@example.org"), "The end of the allotment lease", "I kept the letter in case we ever need it.", when + timedelta(days=9), ["Trash"], files=[("lease.pdf", "application/pdf", pdf("Allotment lease", "Plot 27, by the walnut tree"))])
    box.mails.sort(key=lambda x: x[1])
    return box


# ---------------------------------------------------------------------------- exports ---

def takeout(mails, relabel=None):
    """A mailbox file as Google writes it."""
    out = []
    for n, (labels, when, raw) in enumerate(mails):
        id_ = 1_480_000_000_000_000_000 + int(when.timestamp()) * 1000 + n % 7
        labels = ",".join(f'"{x}"' if "," in x else x for x in (relabel(n, labels) if relabel else labels))
        quoted = re.sub(rb"(?m)^(>*From )", rb">\1", raw).rstrip(b"\n").replace(b"\n", b"\r\n")
        out.append(b"From %d@xxx %s\r\nX-GM-THRID: %d\r\nX-Gmail-Labels: %s\r\n" % (id_, time.strftime("%a %b %d %H:%M:%S +0000 %Y", when.utctimetuple()).encode(), id_, labels.encode()) + quoted + b"\r\n\r\n")
    return b"".join(out)


def store(path, files):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for name, data in files.items():
            z.writestr(name, data)


MAILBOX = "Takeout/Mail/All mail Including Spam and Trash.mbox"


def main(out, years=range(2009, 2027)):
    alex, sam, family = life(ALEX, 1, years).mails, life(SAM, 2, years).mails, life(FAMILY, 3, years).mails
    x = f"{out}/exports"
    whole = takeout(alex[:-30])
    half = len(whole) // 2
    store(f"{x}/{ALEX[1]}/takeout-20261201T080000Z-001.zip", {MAILBOX.replace(".mbox", "-001.mbox"): whole[:half], "Takeout/archive_browser.html": "<html></html>"})
    store(f"{x}/{ALEX[1]}/takeout-20261201T080000Z-002.zip", {MAILBOX.replace(".mbox", "-002.mbox"): whole[half:]})
    kept_online = alex[len(alex) // 3:]                              # the oldest third was purged, some mail was read and filed since
    store(f"{x}/{ALEX[1]}/takeout-20261220T080000Z-001.zip", {MAILBOX: takeout(kept_online, lambda n, labels: [*labels, "Opened", "Archived"] + (["Tax 2026"] if n % 40 == 0 else []))})
    store(f"{x}/{SAM[1]}/takeout-20261202T090000Z-001.zip", {MAILBOX: takeout(sam)})
    folders = {"Sent": "Sent Messages", "Trash": "Deleted Messages", "Spam": "Junk", "Inbox": "INBOX"}
    store(f"{x}/{FAMILY[1]}/iCloud Mail Part 1 of 1.zip", {f"iCloud Mail/{folders.get(labels[0], labels[0])}/{n}.eml": raw for n, (labels, _, raw) in enumerate(family[60:])})
    os.makedirs(f"{x}/{FAMILY[1]}/Old Family Mail.mbox", exist_ok=True)
    with open(f"{x}/{FAMILY[1]}/Old Family Mail.mbox/mbox", "wb") as f:
        for _, when, raw in family[:70]:
            f.write(b"From alex@example.com " + time.strftime("%a %b %d %H:%M:%S %Y", when.utctimetuple()).encode() + b"\n" + raw.rstrip(b"\n") + b"\n\n")
    return {"alex": len(alex), "sam": len(sam), "family": len(family)}


if __name__ == "__main__":
    print(main(sys.argv[1]))
