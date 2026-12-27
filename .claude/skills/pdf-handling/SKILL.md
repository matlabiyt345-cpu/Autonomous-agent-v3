---
name: pdf-handling
description: Read text from PDFs and create simple PDFs. Use when a task involves PDF input or output.
---

# PDF handling

1. Read text with `pdftotext -layout file.pdf -` (Poppler). Check page count with `pdfinfo`.
2. For scanned PDFs with no text, say OCR is needed. Do not guess the text.
3. To create a PDF, write Markdown or HTML and convert it with the tool available (for example `pandoc` or `libreoffice --headless --convert-to pdf`).
4. Check the output file exists and is not empty. Check the page count.
