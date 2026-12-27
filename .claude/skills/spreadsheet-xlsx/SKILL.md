---
name: spreadsheet-xlsx
description: Create or edit Excel (.xlsx) workbooks with openpyxl, including formulas and simple charts. Use for spreadsheet deliverables.
---

# Spreadsheets (.xlsx)

1. Use openpyxl. Put raw data on one sheet and calculations on another.
2. Write formulas as strings (for example `=SUM(B2:B20)`), not computed values, when the user wants a live model.
3. Format headers bold, freeze the top row, and set column widths.
4. Re-open the saved file and check the formulas and sheet names.
5. Do not overwrite an input workbook. Save a new file.
