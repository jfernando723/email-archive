"""Email Archive: keeps emails from several addresses as ordinary files, and shows them like an inbox.

  message.py   one email: when two copies are the same, and what is in it
  textof.py    the words inside an attachment, for searching
  exports.py   finding and reading what Google, Apple and Mail on a Mac export
  store.py     the email files, the plain lists beside them, and the search index
  search.py    what someone types in the search box, turned into a question for the index
  jobs.py      an import, a rebuild of the index, a check of the files: each a program of its own
  watch.py     looks into the exports folder once a minute, and starts those programs one at a time
  show.py      makes an email's own page safe to look at
  server.py    the web server, and the answers the page asks for
  settings.py  the password and who is signed in
  page/        the page itself: one HTML file, one style sheet, one script

Only Python's own library is used. The one other program is pdftotext, for the words in PDFs.
"""

VERSION = "0.1.0"
