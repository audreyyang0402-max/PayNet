// Small client-side CSV export helper used by the admin tables.

// Cells that start with = + - @ (or tab / carriage return) are treated as formulas by Excel
// and Google Sheets. Customer names and other free text are user-controlled, so prefix them
// with an apostrophe to keep an exported file from running anything when it is opened.
function escapeCell(value: unknown): string {
  let text = value === null || value === undefined ? "" : String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  if (/[",\n\r]/.test(text)) text = `"${text.replace(/"/g, '""')}"`;
  return text;
}

export function downloadCsv(filename: string, headers: string[], rows: unknown[][]): void {
  const lines = [headers, ...rows].map((row) => row.map(escapeCell).join(","));
  // The BOM makes Excel read the file as UTF-8, so names with accents or Chinese characters stay intact.
  const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
