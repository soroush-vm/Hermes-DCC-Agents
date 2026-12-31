// Turns the visible content of the page into Markdown. It only reads the page:
// it never clicks, types, or changes anything.
globalThis.__danaExtract = (options) => {
  const SKIP = new Set([
    "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "IFRAME", "OBJECT", "EMBED",
    "VIDEO", "AUDIO", "CANVAS", "SVG", "DATALIST",
  ]);
  const NAV = "nav, footer, [role=navigation], [role=contentinfo]";
  const PRIVATE_INPUT = /^(password|hidden|file|submit|button|reset|image)$/;
  const PRIVATE_AUTOFILL = /one-time-code|password|cc-/;

  const notes = [];
  const stash = [];
  const keep = (text) => `\u0000${stash.push(text) - 1}\u0000`;
  const restore = (text) => text.replace(/\u0000(\d+)\u0000/g, (_, i) => stash[i]);

  const clean = (text) =>
    text
      .replace(/[^\S\n]+/g, " ")
      .replace(/[ \u0001]*\u0001[ \u0001]*/g, "\n") // edges of neighbouring blocks: one line break
      .replace(/ ?\n ?/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  const finish = (text) => restore(clean(text));
  const oneLine = (text) => finish(text).replace(/\s+/g, " ");

  const shadowOf = (el) => {
    try {
      return globalThis.chrome?.dom?.openOrClosedShadowRoot(el) || el.shadowRoot;
    } catch {
      return el.shadowRoot;
    }
  };
  const kids = (el) => {
    if (el.tagName === "SLOT") {
      const assigned = el.assignedNodes();
      if (assigned.length) return assigned;
    }
    return (shadowOf(el) || el).childNodes;
  };
  const walkAll = (el) => Array.from(kids(el), walk).join("");
  const isShown = (el) => {
    const box = el.getBoundingClientRect();
    return box.width > 1 && box.height > 1 && getComputedStyle(el).visibility === "visible";
  };

  function renderRows(rows) {
    const width = Math.max(0, ...rows.map((row) => row.length));
    if (!width) return "";
    const line = (cells) =>
      `| ${Array.from({ length: width }, (_, i) => cells[i] ?? "").join(" | ")} |`;
    const divider = `|${" --- |".repeat(width)}`;
    return `\n\n${keep([line(rows[0]), divider, ...rows.slice(1).map(line)].join("\n"))}\n\n`;
  }
  const cellText = (cell) => oneLine(walkAll(cell)).replace(/\|/g, "\\|");
  const isHidden = (el) => getComputedStyle(el).display === "none";

  function renderTable(table) {
    const rows = [];
    const carried = []; // values of cells that span several rows, by column
    for (const tr of table.rows) {
      if (isHidden(tr)) continue;
      const row = [];
      let col = 0;
      const fillCarried = () => {
        while (carried[col]?.left > 0) {
          carried[col].left -= 1;
          row[col] = carried[col].text;
          col += 1;
        }
      };
      for (const cell of tr.cells) {
        if (isHidden(cell)) continue;
        fillCarried();
        const text = cellText(cell);
        for (let i = 0; i < cell.colSpan; i += 1) {
          row[col] = i === 0 ? text : "";
          if (cell.rowSpan > 1) carried[col] = { left: cell.rowSpan - 1, text: row[col] };
          col += 1;
        }
      }
      fillCarried();
      if (row.some(Boolean)) rows.push(row);
    }
    const caption = table.caption ? `\n\n${oneLine(walkAll(table.caption))}\n\n` : "";
    return caption + renderRows(rows);
  }

  // Tables built from <div role="grid">, common in web apps.
  function renderGrid(grid) {
    const rows = [...grid.querySelectorAll("[role=row]")]
      .filter((row) => !isHidden(row))
      .map((row) =>
        [...row.querySelectorAll("[role=cell], [role=gridcell], [role=columnheader], [role=rowheader]")]
          .filter((cell) => !isHidden(cell))
          .map(cellText)
      )
      .filter((row) => row.some(Boolean));
    if (!rows.length) return null;
    const expected = Number(grid.getAttribute("aria-rowcount"));
    if (expected > rows.length) {
      notes.push(`A table has ${expected} rows but only ${rows.length} are loaded in the page now.`);
    }
    return renderRows(rows);
  }

  function renderList(list) {
    let number = list.tagName === "OL" ? list.start : null;
    const lines = [];
    for (const item of kids(list)) {
      const text = finish(walk(item));
      if (!text) continue;
      const mark = number === null ? "- " : `${number}. `;
      if (number !== null) number += 1;
      lines.push(mark + text.replace(/\n+/g, `\n${" ".repeat(mark.length)}`));
    }
    return lines.length ? `\n\n${keep(lines.join("\n"))}\n\n` : "";
  }

  function renderField(el) {
    const type = (el.type || "").toLowerCase();
    if (PRIVATE_INPUT.test(type) || PRIVATE_AUTOFILL.test(el.autocomplete || "")) return "";
    if (type === "checkbox" || type === "radio") return el.checked ? " [x] " : " [ ] ";
    const value =
      el.tagName === "SELECT"
        ? Array.from(el.selectedOptions, (option) => option.text.trim()).join(", ")
        : el.value;
    return value ? ` ${keep(value.trim())} ` : "";
  }

  function walk(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const parent = node.parentElement;
      if (parent && getComputedStyle(parent).visibility !== "visible") return "";
      return node.data.replace(/[\u0000\u0001]/g, "").replace(/\s+/g, " ");
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return "";

    const el = node;
    const tag = el.tagName.toUpperCase();
    if (SKIP.has(tag)) return "";
    const style = getComputedStyle(el);
    if (style.display === "none") return "";
    if (!options.fullPage && el.matches(NAV)) return "";

    const role = el.getAttribute("role");
    if (tag === "BR") return "\n";
    if (tag === "HR") return "\n\n---\n\n";
    if (tag === "IMG") {
      const alt = clean(el.alt || "");
      return alt ? ` [image: ${alt}] ` : "";
    }
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return renderField(el);
    if (tag === "PRE") {
      const code = el.innerText.replace(/\u0000/g, "").trimEnd();
      return code ? `\n\n${keep(`\`\`\`\n${code}\n\`\`\``)}\n\n` : "";
    }
    if (tag === "TABLE" && role !== "presentation" && role !== "none" && !el.querySelector("table")) {
      return renderTable(el);
    }
    if (role === "grid" || role === "table" || role === "treegrid") {
      const grid = tag === "TABLE" ? null : renderGrid(el);
      if (grid) return grid;
    }
    if (tag === "UL" || tag === "OL") return renderList(el);

    const inner = walkAll(el);
    const heading = /^H([1-6])$/.exec(tag);
    if (heading || role === "heading") {
      const level = heading ? Number(heading[1]) : Number(el.getAttribute("aria-level")) || 2;
      const text = oneLine(inner);
      return text ? `\n\n${"#".repeat(Math.min(6, level))} ${text}\n\n` : "";
    }
    if (tag === "A" && options.includeLinks && /^https?:/.test(el.href)) {
      const text = oneLine(inner);
      return text ? ` [${text}](${el.href}) ` : "";
    }
    if (tag === "BLOCKQUOTE") {
      const text = finish(inner);
      return text ? `\n\n${keep(text.replace(/^/gm, "> "))}\n\n` : "";
    }
    if (tag === "P") return `\n\n${inner}\n\n`;
    if (style.display === "contents" || style.display === "inline") return inner;
    if (style.display.startsWith("inline") || style.display === "table-cell") return ` ${inner} `;
    return `\u0001${inner}\u0001`;
  }

  // Use <main> only when it holds most of the page, so that no content is lost.
  function pickRoot() {
    const mains = [...document.querySelectorAll("main, [role=main]")].filter(isShown);
    if (options.fullPage || mains.length !== 1) return document.body;
    const size = (el) => el.innerText.trim().length;
    return size(mains[0]) >= size(document.body) * 0.5 ? mains[0] : document.body;
  }

  const isPdf = document.contentType === "application/pdf";
  const base = {
    title: document.title,
    url: location.href,
    isPdf,
    visible: window === top || (innerWidth > 50 && innerHeight > 50),
    parentIsTop: window !== top && parent === top && innerWidth > 50 && innerHeight > 50,
    frames: 0,
    notes,
    text: "",
  };
  if (isPdf || !document.body) return base;

  const root = pickRoot();
  const parts = [walk(root)];
  if (root !== document.body) {
    // An open dialog usually sits outside <main>.
    for (const dialog of document.querySelectorAll("dialog[open], [role=dialog]")) {
      if (!root.contains(dialog) && isShown(dialog)) parts.push(walk(dialog));
    }
  }
  base.text = finish(parts.join("\n\n"));
  base.frames = [...document.querySelectorAll("iframe")].filter((frame) => {
    const box = frame.getBoundingClientRect();
    return box.width > 50 && box.height > 50 && isShown(frame);
  }).length;
  if ([...document.querySelectorAll("canvas")].some((c) => isShown(c) && c.width * c.height > 40000)) {
    notes.push("The page draws some content as an image (canvas), and that part cannot be read as text.");
  }
  return base;
};
