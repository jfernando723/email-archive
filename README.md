# email-archive

## Read this before anything else

**This is a personal project, and the code is AI slop. It is not an active project, and
nobody maintains it.**

Every line here was written by an AI. I am not a programmer, and I am too ignorant of
programming to find the errors in AI slop code. Nobody who could find them has looked.

| | |
|---|---|
| **Should you use it?** | **No. I do not recommend that anyone use this code.** |
| **If you use it anyway** | It is entirely at your own risk. It is meant to end up holding the only copy of somebody's old email. Nothing here is promised to work, to be safe, or to keep a single one of yours. |
| **Is it maintained?** | **No.** It was put here once, for one NAS. The repository is archived, which means read-only: nothing is being worked on here. |
| **Updates** | Unlikely. Assume this is the last version there will ever be. The software it is built on will go out of date and nobody will repair it. |
| **Support** | None. Zero. Issues and pull requests will most likely never be read. |
| **Has it run on a real NAS?** | **No.** It has only ever run on its author's laptop and inside an automated test build, and only with made-up email. No real export from Google or Apple has been through it. Everything below about a NAS or an export is what it was designed to do, not what it has been seen to do. |

It is public for one reason: so that my own NAS can download it without my carrying a
file to it. That is all.

## What it is

Google and Apple let you download your email. email-archive takes those downloads, **keeps
every email once, as an ordinary `.eml` file**, and shows them like an inbox: read, search
(also inside PDF and Office attachments), save what was attached.

- Several addresses in one archive, behind one password.
- An export may hold what an earlier one held. An email that is already there is recognised
  and not written twice; its labels are combined.
- It never sends, fetches or collects anything. It has no delete button, and it never changes
  an email it has written.
- The files are the archive. The search index only makes it quick, and is made again from the
  files when it is lost.

It is Python's own library, one web page without a framework, and `pdftotext`.

**It is built for one machine, and every setting in it is that machine's:**

| | |
|---|---|
| Machine | Synology DS920+ (Intel Celeron J4125, 4 cores, 8 GB) |
| System | DSM 7.4.1, with Container Manager |

No other machine has been tried. There is also an image for ARM processors, for the day that
NAS is replaced; it has only ever run on a build machine.

## If you run it anyway

There is an image, because my own NAS uses it: `ghcr.io/jfernando723/email-archive:0.1.0`. It
was built once, when it was published, and **is not rebuilt as the software inside it goes out
of date.** If you want a current one, build it yourself (below).

1. **Control Panel → Shared Folder:** make `EmailArchive`, with **data checksum** on. Make two
   folders in it, `exports` and `mail`. The user named in the compose text must be able to
   read the first and write the second. `1031:100` is a user of that one NAS and its group
   "users": put in the number of yours.
2. **Container Manager → Project → Create.** Project name `email-archive`. Path: a new folder,
   `docker/email-archive`. Source: **Create docker-compose.yml**, and paste
   [`docker-compose.yml`](docker-compose.yml). **Next**, **Next**, **Done**. Container Manager
   downloads the image by itself.
3. **Check:** `http://<the NAS>:6245` asks you to choose a password. Do it at once: whoever opens
   that page first chooses it.

**Building it yourself** also runs all the tests; if one fails, no image is made.

```
git clone https://github.com/jfernando723/email-archive.git
cd email-archive
docker build -t ghcr.io/jfernando723/email-archive:0.1.0 .
```

## Put emails in

In `exports`, make a folder named after the email address, and copy the export into it as it
was downloaded, still zipped, every piece of it. It is looked at once a minute, read when it
has stopped changing, and never altered. The **Imports** page shows how far it is, and then a
report.

| It reads | |
|---|---|
| Google Takeout | `.zip` or `.tgz` with `.mbox` files inside, in as many pieces as there are |
| Apple's copy of your data | `.zip` with `.eml` or `.mbox` files |
| Mail on a Mac | `Name.mbox` folders, and its own `.emlx` files |
| Others | `.mbox`, `.eml`, and folders of them |

**The report** says how many emails were in the export, new, already here, twice in it, left
out as spam, and not readable. The numbers add up, and only when nothing is in doubt does it
say that every email is accounted for. Beside it is a list of every email in the export and
what became of it.

**Left out:** what was in Spam, and anything empty, only partly there, or larger than 100 MB.
An email that cannot be taken apart is kept as it came.

## What is kept

```
mail/<address>/2014/03/2014-03-07_1432_dinner-on-friday_a1b2c3d4e5f6.eml
mail/<address>/import-lists/<when>_<export>.csv and .json
mail/READ ME FIRST.txt
```

A file is written once, read back from the disk, and compared. Its name ends in the beginning
of a fingerprint of the email, so a damaged one can be told. All files are read and compared
once a month.

**When are two emails the same?** When everything is the same except what exporters are known
to change: the lines they add at the top, line ends, how long header lines are folded, a `>`
before a line that begins with "From", and empty lines at the end. In doubt both are kept.

**Back up `EmailArchive`.** To move to another machine, copy `mail` there and install: the
index is made again from it, and a new password is asked for.

**The password is forgotten:** make a folder named `RESET PASSWORD` in `mail`, and open the
page.

## What it takes

It may use 512 MB of memory and is last in line for the processor. Doing nothing it uses about
17 MB. Imports run one at a time, in a program of their own that ends.

## What it does not do

Read Outlook's PST files, search scanned pages, collect mail from a server, send mail, or keep
several people's mail apart.

## What is not known

| | |
|---|---|
| A real export | None has been through it. Those in its tests are made up, after what others have written about theirs. |
| The NAS it is built for | It has never been installed there. |
| Its speed there | About half an hour for 100,000 emails. An estimate, not a measurement. |
| ARM processors | The image for them has only ever run on a build machine. |
| Upgrades | There has never been a second version, so none has ever been tested. |
| The ready-made image | Built once and left. Python, Poppler and everything else in it stay at the versions of that day. |

## Tests

`python3 tests/run.py`. All the mail in them is made up. The image build runs them, so an image
whose tests fail cannot exist. `scripts/container-check.sh` then starts the built image from
the compose text and checks it, and the workflow proves that Docker 24 (Container Manager's
engine) loads and starts it. `tests/browsers/look.py` walks through the page in Safari's
engine and Firefox; it needs a Mac, and is run by hand.

## Licence

email-archive's own code is under the MIT licence ([`LICENSE`](LICENSE)): do what you like with
it, and expect nothing from it.

The image also contains other people's software under their own licences, including GPL programs
(Poppler, BusyBox). [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md) says what is in it and
where the source of each is.
