# Invoices

`invoice(lines, vat_percent)` returns an invoice as text. Quantities and prices are given as text, for example "0.333".

Our accountant's rules:
- Every line is rounded to whole cents, and half a cent is rounded up: 0.125 becomes 0.13.
- The subtotal is the sum of the amounts that are printed on the lines.
- VAT is calculated once, on the subtotal, and rounded in the same way.
- The total is the sum of the printed subtotal and the printed VAT.
