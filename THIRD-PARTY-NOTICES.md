# Third-party notices

email-archive's own code is covered by the `LICENSE` file beside this one. A container image of
it also contains other people's software, each under its own licence. This file says what is in
such an image, on what terms, and where its source is.

It is written in good faith by people who are not lawyers.

## The short version

| | |
|---|---|
| **The image as a whole** | Contains programs under the GNU General Public License, Poppler and BusyBox among them. You may run it and pass it on; if you pass it on, the GPL's terms come with those parts, including saying where their source is, as below. |
| **email-archive's own code** | MIT (`LICENSE`). It runs Poppler's `pdftotext` as a separate program. |
| **Exactly what is installed** | Each release has two lists beside the image, one for each kind of processor: `email-archive-<version>-amd64-packages.txt` and `email-archive-<version>-arm64-packages.txt`. A line names an Alpine package with its version, then in braces the package it was built from, then in brackets its licence. An image tells the same by itself: `docker run --rm --entrypoint apk <image> list --installed`. |

## What is in the image

| Component | What it is for | Licence |
|---|---|---|
| **Poppler 25.12** (Alpine's packages `poppler-utils` and `poppler`) | `pdftotext`, which reads the words in PDF attachments | GPL-2.0-or-later |
| The libraries Poppler needs, from Alpine | Fonts, pictures, colours and signatures in a PDF | Their own, each named in the lists |
| **Python 3.14** (the official image `python:3.14.11-alpine3.25`) | Runs email-archive | Python Software Foundation License 2.0 |
| **Alpine Linux 3.25**, the minimal system underneath | BusyBox, the C library and the like | Many packages under many licences, most of them GPL, LGPL, BSD or MIT, each named in the lists |

email-archive changes none of these programs, and adds nothing of its own to them.

## Where the source is

| | |
|---|---|
| **Alpine's packages**, Poppler and BusyBox too | They are Alpine's own, unchanged. The recipe of each is in <https://gitlab.alpinelinux.org/alpine/aports>, branch `3.25-stable`, in the folder named like the word in braces in the list; it says where the source comes from and what was changed. Alpine keeps the sources themselves at <https://distfiles.alpinelinux.org/distfiles/v3.25/>. |
| **Poppler**, from its makers | <https://poppler.freedesktop.org/releases.html> |
| **Python** | <https://www.python.org/ftp/python/3.14.11/>. How its image is made: <https://github.com/docker-library/python> |

Those directions are how the source is offered: from those projects' own servers, free of
charge, for the versions in the image. The image's publisher keeps no second copy and provides
no support.
