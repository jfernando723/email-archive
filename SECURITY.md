# Security

**Assume this software is not secure.** It is a personal project that nobody maintains; the
code was written by an AI and has never been reviewed by anyone able to judge it. It is
unlikely to be updated, so problems found later, in it or in what it is built on, will most likely stay
unfixed. The author does not recommend that anyone use it.

What follows describes what it was meant to do. None of it is a promise.

## What email-archive is built to withstand, and what it is not

It was made for one household: a NAS at home, reached over the home network or a private
VPN. Read this before putting it anywhere else.

| | |
|---|---|
| **Do not expose it to the internet.** | It speaks plain http: on the way, anybody can read the password and the mail. A VPN takes care of that; a forwarded port does not. |
| **One password opens all of it.** | There are no users. Whoever has the password can read every address's mail. Wrong ones are answered more and more slowly, for everybody at once: somebody on your network can so keep others from signing in for as long as they go on. A browser that is signed in already is not affected. |
| **Browsers do not keep the services of one machine apart.** | Being signed in is a cookie, and a cookie belongs to a machine, not to a port. Every other web service on the same NAS is sent this one's, so run none there that you do not trust. |
| **The emails lie there as plain files.** | That is the point of it: they can be read without this program. Whoever can read the shared folder needs no password. |
| **It can reach two folders.** | It can only read `exports`, and it writes in `mail`. The image's own filesystem is read-only, and it runs as an ordinary user with every capability dropped. It makes no connections of its own. |

## An email is written by a stranger

| | |
|---|---|
| **Its page** | Is written anew from a list of harmless things: no scripts, no forms, no frames, nothing that loads. The answer also forbids the browser all of that, and the page is shown in a frame that may not run scripts. Each of the three is meant to do alone. |
| **An email made to do harm to the program** | Reading one is meant to take time and memory in proportion to its size, whatever is in it. One that still takes minutes is stopped and kept as plain text, so that the emails after it are not held up. |
| **Pictures from the internet** | Are left out, because loading them tells the sender that the email was opened. "Show them" loads them for that one email. |
| **Attachments** | Pictures, PDFs and plain text open in the browser. Everything else, web pages too, is only ever saved. |
| **Words inside attachments** | Office files are read by Python with a limit on how far they may unpack. PDFs are read by `pdftotext`, a program of its own with a limit on time and memory and no way to write a file. |
| **Subjects and names** | Are put into the page as text, never as markup. In the lists, one that begins like a formula gets a `'` before it, so that a spreadsheet does not run it. |

## What is written down

The log names exports, addresses and numbers of emails, and the file of an email that could
not be read. It never says what an email says or what was searched for. The password is kept as
a slow hash beside the search index.

## Reporting a problem

There is no support and no promise that a report will be read or acted on. If you have
found something that puts other people at risk, please do not post the details in a
public issue: use **Security → Report a vulnerability** on this repository if it is
offered. If it matters to you that the problem is fixed, fix it in your own copy; the
licence lets you.
