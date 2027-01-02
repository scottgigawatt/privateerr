/*
 * Copyright 2026-2027 Scott Gigawatt
 *
 * SPDX-License-Identifier: Apache-2.0
 *
 * sort-tables.js: Add keyboard-operable sorting to marked reference tables.
 */

const tableCollator = new Intl.Collator(document.documentElement.lang, { numeric: true });

/* Bind new tables after instant navigation and leave existing buttons in place. */
document$.subscribe(() => {
  for (const table of document.querySelectorAll(".privateerr-sortable table:not([data-sort-ready])")) {
    table.dataset.sortReady = "";
    const body = table.tBodies[0];
    const headers = Array.from(table.tHead.rows[0].cells);

    for (const [column, header] of headers.entries()) {
      const button = document.createElement("button");
      button.type = "button";
      button.append(...header.childNodes);
      button.addEventListener("click", () => {
        const descending = header.getAttribute("aria-sort") === "ascending";
        const rows = Array.from(body.rows);
        rows.sort((left, right) => {
          const order = tableCollator.compare(left.cells[column].textContent, right.cells[column].textContent);
          return descending ? -order : order;
        });

        for (const otherHeader of headers) {
          otherHeader.removeAttribute("aria-sort");
        }
        header.setAttribute("aria-sort", descending ? "descending" : "ascending");
        body.append(...rows);
      });
      header.append(button);
    }
  }
});
