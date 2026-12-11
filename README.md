# PaperShift

A web app to convert files and edit PDFs. Flask backend, plain HTML/CSS/JavaScript frontend.

## Run it

1. Install **Python 3.10 or newer** (on Windows, tick "Add Python to PATH").
2. Install **LibreOffice** (free, libreoffice.org). Word, Excel and PowerPoint to PDF need it.
3. Windows: double-click `run.bat`. macOS/Linux: `./run.sh`.
4. Open http://127.0.0.1:5000

The first start downloads the libraries, so it needs internet. If LibreOffice is installed
somewhere unusual, set `SOFFICE_PATH` to the full path of the `soffice` program.

With Docker instead: `docker build -t papershift .` then `docker run -p 5000:5000 papershift`.

## Features

| Group | Tools |
|---|---|
| To PDF | Word, Excel, PowerPoint, images |
| From PDF | Word, Excel, PowerPoint, JPG/PNG |
| Images | JPG to PNG, PNG to JPG |
| PDF | Editor, merge, split, rotate, compress, watermark, page numbers |

The editor can rewrite a line of existing text, add text, draw or sign, highlight, draw boxes,
erase content, insert images, and reorder or delete pages, with undo and redo.

## UI/UX decisions

- **Start from the file or the task:** drop a file on the home page to see only the tools that fit it, or browse and search by task.
- **Same three steps everywhere:** add file, choose options, download.
- **Visible status:** upload progress, a processing state, cancel, and a clear ready state.
- **Plain error messages** that say what to do.
- **Responsive:** one column on phones, with a scrolling editor toolbar.
- **Accessible basics:** keyboard focus outlines, labelled controls, skip link, light and dark themes, reduced motion.

## How it works

    browser  -->  app.py (routes, validation)  -->  converters.py / editor.py  -->  download

| Job | Library |
|---|---|
| Office to PDF | LibreOffice (headless) |
| PDF to Word | pdf2docx |
| PDF to Excel | pdfplumber + openpyxl |
| PDF to PowerPoint | PyMuPDF + python-pptx |
| PDF tools and editing | PyMuPDF |
| Images | Pillow |

Conversion files live in a temporary folder that is deleted after each request. Editor files are
kept while you work and removed after an hour of inactivity (when the next file is opened).

## Tests

    pip install -r requirements-dev.txt
    python -m pytest

## Limitations

- No OCR: scanned PDFs cannot become Word or Excel.
- PDF to Word/Excel is approximate for complex layouts. Excel works best on tables with borders.
- PDF to PowerPoint slides are pictures of the pages; the text is in the speaker notes.
- Rewriting text uses standard fonts, so it may not match the original exactly. It works line by line.
- Watermarks support Latin letters only. Password-protected PDFs are not accepted.
- 50 MB upload limit (set `PAPERSHIFT_MAX_MB` to change it).

## Before putting it online

It is built to run on your own computer. A public server also needs HTTPS, rate limiting, user
isolation and a sandbox for LibreOffice. PyMuPDF is licensed under AGPL, so check that licence
if you publish or sell the app.
