"use strict";

const state = {
  view: "all",          // "all" | "todo" | "browse" (a category and/or author picked in the sidebar)
  category: null,       // picked category ("" = Uncategorized), or null
  author: null,         // picked author ("" = Unknown author), or null
  authorLabel: null,    // how that author is shown, e.g. "Berg (van der), Jan"
  sort: localStorage.getItem("sort") || "uploaded_at",
  order: localStorage.getItem("order") || "desc",
  group: localStorage.getItem("group") || "none",
  layout: localStorage.getItem("layout") || "list",
  format: localStorage.getItem("format") === "pdf" ? "pdf" : "epub",   // "epub" | "pdf"
  q: "",
  books: [],
  config: { password: false, open_in_app: true },
  categories: [],
};

const $ = (sel) => document.querySelector(sel);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 401) { location.href = "/login"; throw new Error("Please log in"); }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || res.statusText);
  return body;
}

function sendJson(path, body, method = "POST") {
  return api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

// "1 book", "2 books"
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// Show a message in a box that is hidden while it has nothing to say.
function setMessage(selector, text) {
  const box = $(selector);
  box.textContent = text || "";
  box.hidden = !text;
}

const showStatus = (text) => setMessage("#status", text);

function remember(key, value) {
  state[key] = value;
  localStorage.setItem(key, value);
}

function formatDate(iso) {
  if (!iso) return "";
  if (iso.length <= 7) return iso;   // "2001" or "2001-05"
  // A plain date ("2001-05-12") is read as local time so it never shifts a day.
  return new Date(iso.length === 10 ? iso + "T00:00:00" : iso).toLocaleDateString();
}

/* ---------- data loading ---------- */

async function loadFacets() {
  const params = new URLSearchParams({ format: state.format });
  // With a category picked, the author list only shows that category's authors.
  if (state.view === "browse" && state.category !== null) params.set("category", state.category);
  const f = await api("/api/facets?" + params);
  $("#count-all").textContent = f.total;
  $("#count-todo").textContent = f.todo ? `${f.todo - f.todo_done}/${f.todo}` : "0";
  fillFacetList($("#categories"), f.categories, "category", "Uncategorized");
  fillFacetList($("#authors"), f.authors, "author", "Unknown author");
  $("#author-list").replaceChildren(...f.authors.filter((a) => a.name).map((a) => el("option", { value: a.name })));
}

function fillFacetList(ul, items, kind, emptyLabel) {
  ul.replaceChildren(...items.map((item) => {
    const active = state.view === "browse" && state[kind] === item.name;
    return el("li", {},
      el("a", { href: "#", class: active ? "active" : "", onclick: (e) => { e.preventDefault(); pick(kind, item.name, item.display || item.name); } },
        item.display || item.name || emptyLabel, el("span", {}, item.count)));
  }));
}

async function loadBooks() {
  const params = new URLSearchParams({ sort: state.sort, order: state.order });
  if (state.q) params.set("q", state.q);
  if (state.format) params.set("format", state.format);
  if (state.view === "todo") params.set("todo", "1");
  if (state.view === "browse") {
    if (state.category !== null) params.set("category", state.category);
    if (state.author !== null) params.set("author", state.author);
  }
  state.books = await api("/api/books?" + params);
  render();
}

async function loadCategories() {
  try {
    state.categories = await api("/api/categories");
    return true;
  } catch (e) {
    // Happens when the page is newer than the running server: the app needs a restart.
    console.error(e);
    return false;
  }
}

async function refresh() {
  await Promise.all([loadFacets(), loadBooks(), loadCategories()]);
}

function setView(view) {
  state.view = view;
  state.category = state.author = state.authorLabel = null;
  showActiveView();
  refresh();
}

// Clicking a category shows its books and narrows the author list to its authors; clicking an
// author then narrows to that author's books within the category. Clicking a picked one again
// unpicks it.
function pick(kind, name, label) {
  if (state.view !== "browse") { state.category = state.author = state.authorLabel = null; }
  if (kind === "category") {
    state.category = state.category === name ? null : name;
    state.author = state.authorLabel = null;
  } else if (state.author === name) {
    state.author = state.authorLabel = null;
  } else {
    state.author = name;
    state.authorLabel = label;
  }
  state.view = state.category === null && state.author === null ? "all" : "browse";
  showActiveView();
  refresh();
}

function showActiveView() {
  const view = state.view;
  document.querySelectorAll(".sidebar a[data-view]").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
}

/* ---------- rendering ---------- */

function viewTitle() {
  if (state.view === "todo") return "To Read";
  if (state.view === "browse") {
    const parts = [];
    if (state.category !== null) parts.push("Category: " + (state.category || "Uncategorized"));
    if (state.author !== null) parts.push("Author: " + (state.authorLabel || "Unknown author"));
    return parts.join(" · ");
  }
  return "All books";
}

function render() {
  $("#view-title").textContent = viewTitle();
  $("#empty").hidden = state.books.length > 0;
  const container = $("#books");
  if (state.view === "todo") {
    container.replaceChildren(el("div", { class: "todo-list" }, state.books.map(todoItem)));
    return;
  }
  const wrap = (books) => state.layout === "covers"
    ? el("div", { class: "grid" }, books.map(bookCard))
    : el("div", { class: "todo-list" }, books.map(bookRow));
  // Which levels of fold-out groups to show. Grouping by category gives author groups inside
  // each category. A category or author picked in the sidebar is not grouped again.
  const pickedCat = state.view === "browse" && state.category !== null;
  const pickedAuthor = state.view === "browse" && state.author !== null;
  let levels = [];
  if (state.group === "category" && !pickedCat) levels = ["category", "author"];
  if (state.group === "author") levels = ["author"];
  if (pickedAuthor) levels = levels.filter((l) => l !== "author");
  if (!levels.length) {
    container.replaceChildren(wrap(state.books));
    return;
  }
  const allGroups = [];
  const groupEls = buildGroups(state.books, levels, "", wrap, allGroups);
  const setAll = (open) => allGroups.forEach((d) => { d.open = open; });
  container.replaceChildren(
    el("div", { class: "fold-all" },
      el("button", { type: "button", onclick: () => setAll(false) }, "Fold all"),
      el("button", { type: "button", onclick: () => setAll(true) }, "Unfold all")),
    ...groupEls);
}

function groupKey(book, field) {
  return field === "author" ? (book.author_display || "Unknown author") : (book.category || "Uncategorized");
}

// Build fold-out groups for the first field in `levels`, with groups for the next field inside.
// Each group folds open and shut by clicking its heading; folded groups are remembered.
function buildGroups(books, levels, parentPath, wrap, allGroups) {
  const [field, ...rest] = levels;
  const groups = new Map();
  for (const b of books) {
    const key = groupKey(b, field);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(b);
  }
  const storeKey = state.group + ":" + levels.length;   // separate memory per kind of grouping
  const names = [...groups.keys()].sort((a, b) => a.localeCompare(b));
  return names.map((name) => {
    const path = parentPath + "\u0001" + name;
    const inner = rest.length ? buildGroups(groups.get(name), rest, path, wrap, allGroups) : [wrap(groups.get(name))];
    const details = el("details", { class: "group level-" + (parentPath.split("\u0001").length), open: !foldedGroups(storeKey).has(path) },
      el("summary", { class: "group-title" }, `${name} (${groups.get(name).length})`),
      ...inner);
    details.addEventListener("toggle", () => {
      const set = foldedGroups(storeKey);
      if (details.open) set.delete(path); else set.add(path);
      localStorage.setItem("folded:" + storeKey, JSON.stringify([...set]));
    });
    allGroups.push(details);
    return details;
  });
}

function foldedGroups(groupField) {
  try { return new Set(JSON.parse(localStorage.getItem("folded:" + groupField) || "[]")); } catch { return new Set(); }
}

function coverEl(book, cls = "cover") {
  if (book.has_cover) return el("div", { class: cls }, el("img", { src: `/api/books/${book.id}/cover`, alt: "", loading: "lazy" }));
  return el("div", { class: cls }, book.title);
}

function formatBadge(book) {
  return book.format === "pdf" ? el("span", { class: "format-badge" }, "PDF") : null;
}

function titleLine(book) {
  return el("div", { class: "title" }, book.title, formatBadge(book));
}

// A small cover for the list views, or an empty box when the book has none.
function thumb(book, lazy = true) {
  return book.has_cover
    ? el("img", { src: `/api/books/${book.id}/cover`, alt: "", loading: lazy ? "lazy" : false })
    : el("div", { class: "mini" });
}

function detailsLine(book, author) {
  return el("div", { class: "meta" }, [author, book.category, book.pub_date && formatDate(book.pub_date)].filter(Boolean).join(" · "));
}

const addedLine = (book) => el("div", { class: "meta" }, "Added " + formatDate(book.uploaded_at));

function stars(book) {
  return el("span", { class: "stars", title: book.rating ? `${book.rating} of 5 stars` : "Not rated" },
    [1, 2, 3, 4, 5].map((n) => el("button", {
      type: "button",
      class: n <= book.rating ? "lit" : "",
      "aria-label": `${n} star${n > 1 ? "s" : ""}`,
      // Clicking the current rating again clears it.
      onclick: () => updateBook(book.id, { rating: book.rating === n ? 0 : n }),
    }, "★")));
}

function bookCard(book) {
  return el("article", { class: "card clickable", title: "Click to read", onclick: openOnClick(book) },
    coverEl(book),
    el("div", { class: "body" },
      titleLine(book),
      el("div", { class: "meta" }, book.author_display || "Unknown author"),
      el("div", { class: "meta" },
        book.category ? el("span", { class: "tag" }, book.category) : null,
        book.pub_date ? ` Published ${formatDate(book.pub_date)}` : ""),
      addedLine(book),
      stars(book),
      bookActions(book)));
}

function bookActions(book) {
  return el("div", { class: "actions" },
    el("button", {
      type: "button", class: book.in_todo ? "on" : "",
      onclick: () => updateBook(book.id, { in_todo: !book.in_todo }),
    }, book.in_todo ? "✓ To Read" : "+ To Read"),
    state.config.open_in_app ? el("button", { type: "button", onclick: () => openInApp(book) }, "Open in app") : null,
    el("button", { type: "button", onclick: () => openEdit(book) }, "Edit"),
    el("button", { type: "button", onclick: () => { location.href = `/api/books/${book.id}/download`; } }, "Download"),
    el("button", { type: "button", onclick: () => deleteBook(book) }, "Delete"));
}

// Clicking a book (but not one of its buttons) opens it in the reader.
function openOnClick(book) {
  return (e) => {
    if (e.target.closest("button, input, a, select, textarea")) return;
    location.href = `/read/${book.id}`;
  };
}

function bookRow(book) {
  return el("div", { class: "todo-item book-row clickable", title: "Click to read", onclick: openOnClick(book) },
    thumb(book),
    el("div", {},
      titleLine(book),
      detailsLine(book, book.author_display || "Unknown author"),
      addedLine(book),
      stars(book)),
    bookActions(book));
}

function todoItem(book) {
  return el("div", { class: "todo-item clickable" + (book.todo_done ? " done" : ""), title: "Click to read", onclick: openOnClick(book) },
    el("input", {
      type: "checkbox", checked: book.todo_done, title: "Mark as read",
      onchange: (e) => updateBook(book.id, { todo_done: e.target.checked }),
    }),
    thumb(book, false),
    el("div", {},
      titleLine(book),
      detailsLine(book, book.author_display),
      stars(book)),
    el("button", { type: "button", onclick: () => updateBook(book.id, { in_todo: false }) }, "Remove"));
}

/* ---------- actions ---------- */

async function updateBook(id, changes) {
  try {
    await sendJson(`/api/books/${id}`, changes, "PATCH");
    await refresh();
  } catch (e) {
    showStatus("Could not save: " + e.message);
  }
}

async function openInApp(book) {
  try {
    await api(`/api/books/${book.id}/open`, { method: "POST" });
  } catch (e) {
    showStatus(e.message);
  }
}

async function deleteBook(book) {
  if (!confirm(`Delete "${book.title}" from the library? The ${book.format.toUpperCase()} file is moved to the "deleted" folder in your library folder.`)) return;
  await api(`/api/books/${book.id}`, { method: "DELETE" });
  refresh();
}

// Category: pick one from the list (the list is managed in Settings).
function fillCategoryPick(current) {
  const names = state.categories.map((c) => c.name);
  if (current && !names.includes(current)) names.push(current);
  names.sort((a, b) => a.localeCompare(b));
  $("#category-pick").replaceChildren(
    el("option", { value: "" }, "— No category —"),
    ...names.map((n) => el("option", { value: n }, n)));
  $("#category-pick").value = current;
}

let editing = null;
function openEdit(book) {
  editing = book;
  const form = $("#edit-form");
  for (const f of ["title", "author", "pub_date", "description"]) form.elements[f].value = book[f] || "";
  fillCategoryPick(book.category || "");
  $("#edit-dialog").showModal();
}

// Enter saves. Without this the browser would use the first button, Cancel. In the
// description field Enter still starts a new line.
$("#edit-form").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing || e.shiftKey || e.target.tagName === "TEXTAREA" || e.target.tagName === "BUTTON") return;
  e.preventDefault();
  $("#edit-form").requestSubmit($("#edit-form button[value=save]"));
});
$("#edit-dialog").addEventListener("close", () => {
  if ($("#edit-dialog").returnValue !== "save" || !editing) return;
  const form = $("#edit-form");
  const changes = {};
  for (const f of ["title", "author", "pub_date", "description"]) changes[f] = form.elements[f].value;
  changes.category = form.elements.category_pick.value;
  updateBook(editing.id, changes);
  editing = null;
});

async function uploadFiles(fileList) {
  const files = [...fileList].filter((f) => /\.(epub|pdf)$/i.test(f.name));
  if (!files.length) { showStatus("Only .epub and .pdf files can be added."); return; }
  showStatus(`Adding ${plural(files.length, "ebook")}…`);
  const data = new FormData();
  files.forEach((f) => data.append("files", f));
  try {
    const result = await api("/api/books", { method: "POST", body: data });
    const lines = [`Added ${plural(result.added.length, "ebook")}.`];
    for (const s of result.skipped) lines.push(`Skipped ${s.name}: ${s.reason}`);
    showStatus(lines.join("\n"));
    setTimeout(() => { if (!result.skipped.length) showStatus(""); }, 4000);
  } catch (e) {
    showStatus("Upload failed: " + e.message);
  }
  refresh();
}

/* ---------- settings: categories ---------- */

const settingsError = (text) => setMessage("#settings-error", text);

function renderCategoryAdmin() {
  const list = $("#category-admin");
  if (!state.categories.length) {
    list.replaceChildren(el("li", { class: "hint" }, "No categories yet. Add one above."));
    return;
  }
  list.replaceChildren(...state.categories.map((cat) => {
    const input = el("input", { value: cat.name, "aria-label": "Category name" });
    const save = el("button", { type: "button", disabled: true }, "Rename");
    input.addEventListener("input", () => { save.disabled = !input.value.trim() || input.value.trim() === cat.name; });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !save.disabled) { e.preventDefault(); save.click(); } });
    save.addEventListener("click", () => categoryAction("/api/categories/rename", { name: cat.name, new_name: input.value }));
    return el("li", {},
      input,
      el("span", { class: "count" }, plural(cat.count, "book")),
      save,
      el("button", {
        type: "button",
        onclick: () => {
          const msg = cat.count
            ? `Delete the category "${cat.name}"? Its ${plural(cat.count, "book")} will have no category.`
            : `Delete the category "${cat.name}"?`;
          if (confirm(msg)) categoryAction("/api/categories/delete", { name: cat.name });
        },
      }, "Delete"));
  }));
}

async function categoryAction(url, body) {
  try {
    state.categories = await sendJson(url, body);
    settingsError("");
    renderCategoryAdmin();
    refresh();
    return true;
  } catch (e) {
    settingsError(e.message);
    return false;
  }
}

$("#settings-btn").addEventListener("click", async () => {
  $("#settings-dialog").showModal();
  showSettingsTab("categories");
  const ok = await loadCategories();
  settingsError(ok ? "" : "Could not load the categories. Restart the app (close its window, then start it again) and refresh this page.");
  renderCategoryAdmin();
});
$("#settings-close").addEventListener("click", () => $("#settings-dialog").close());
$("#category-add").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = e.target.elements.name;
  if (await categoryAction("/api/categories", { name: input.value })) input.value = "";
  input.focus();
});

/* ---------- settings: tabs ---------- */

function showSettingsTab(name) {
  for (const tab of document.querySelectorAll(".settings-tabs [data-tab]")) {
    tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
  }
  for (const panel of document.querySelectorAll("#settings-dialog [data-panel]")) {
    panel.hidden = panel.dataset.panel !== name;
  }
  if (name === "update") loadUpdateStatus();
}
for (const tab of document.querySelectorAll(".settings-tabs [data-tab]")) {
  tab.addEventListener("click", () => showSettingsTab(tab.dataset.tab));
}

/* ---------- settings: software update ---------- */

const update = { status: null };

const updateError = (text) => setMessage("#update-error", text);

async function loadUpdateStatus() {
  try {
    update.status = await api("/api/update");
    const s = update.status;
    $("#update-installed").textContent = s.installed;
    $("#update-repo").textContent = "github.com/" + s.repo;
    $("#update-repo").href = `https://github.com/${s.repo}/releases`;
    $("#update-how").textContent = s.can_install
      ? " · updated by downloading the new files"
      : " · read-only here, so updated by hand";
  } catch (e) {
    $("#update-installed").textContent = "unknown";
  }
}

function manualSteps(info) {
  const zip = `https://github.com/${update.status.repo}/archive/${info.ref === "main" ? "refs/heads/main" : "refs/tags/" + info.ref}.zip`;
  const download = el("li", {}, "Download ", el("a", { href: zip, target: "_blank", rel: "noopener" }, "the new version"), " and unzip it.");
  const items = update.status.docker
    ? [
        download,
        el("li", {}, "Copy its files over the app folder on the NAS, except docker-compose.yml (yours holds your password)."),
        el("li", {}, "In Container Manager, Stop and Start the app (Action > Build if requirements.txt or the Dockerfile changed)."),
        el("li", {}, "To install updates from this page instead: in your docker-compose.yml change the line ",
          el("code", {}, "- ./:/app:ro"), " to ", el("code", {}, "- ./:/app"), " and choose Action > Build once."),
      ]
    : [
        download,
        el("li", {}, "Copy its files over the app folder, then start the app again."),
      ];
  return [el("p", {}, "This copy can't be updated from this page because its app folder is read-only. Update by hand:"),
    el("ol", { class: "update-steps" }, items)];
}

$("#update-check").addEventListener("click", async () => {
  const button = $("#update-check");
  button.disabled = true;
  updateError("");
  setMessage("#update-progress", "");
  $("#update-result").hidden = true;
  try {
    if (!update.status) await loadUpdateStatus();
    const info = await api("/api/update/check", { method: "POST" });
    $("#update-result").replaceChildren(...newestVersion(info), ...versionList(info));
    $("#update-result").hidden = false;
  } catch (e) {
    updateError(e.message);
  } finally {
    button.disabled = false;
  }
});

// The newest version in a box with its notes and Install button, or a line saying this is the newest.
function newestVersion(info) {
  if (!info.newer) {
    return [el("p", { class: "muted" }, info.latest
      ? `You have the latest version (${info.latest} is the newest on GitHub).`
      : "You have the latest version: no versions are published on GitHub yet.")];
  }
  const canInstall = update.status.can_install;
  return [el("div", { class: "update-box" },
    el("p", {}, "Version ", el("strong", {}, info.latest), " is available."),
    info.notes ? renderMarkdown(info.notes) : null,
    canInstall
      ? installButton({ tag: info.latest, state: "newer", self_updating: true }, `Install ${info.latest} and restart`, "primary")
      : manualSteps(info),
    canInstall
      ? el("small", { class: "muted" }, "The replaced files are kept in update-backup first. Your books, ratings and To Read list aren't touched.")
      : null)];
}

function versionList(info) {
  const vs = info.versions || [];
  if (vs.length < 2) return [];
  const rows = vs.map((v) => {
    const parts = [el("strong", {}, v.tag)];
    if (v.state === "installed") {
      parts.push(el("span", { class: "badge-inline on" }, "Installed"));
    } else if (update.status.can_install) {
      parts.push(v.state === "newer"
        ? installButton(v, "Install", "primary")
        : installButton(v, "Go back to this version", ""));
      if (!v.self_updating) parts.push(el("small", { class: "muted" }, "can't update itself afterwards"));
    }
    return el("li", {}, parts);
  });
  return [
    el("h3", {}, "All versions"),
    el("p", { class: "muted" }, update.status.can_install
      ? "Install any version, also an older one to go back. Your books, ratings and To Read list aren't touched. "
      : "The versions published on GitHub. ",
      el("a", { href: info.releases_url, target: "_blank", rel: "noopener" }, "What's in each version")),
    el("ul", { class: "version-list" }, rows),
  ];
}

// Release notes are written in Markdown on GitHub: show headings, lists, bold, italics and code.
// Built from DOM nodes (never innerHTML), so nothing in the notes can run as code.
function inlineMarkdown(text) {
  const parts = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const t = m[0];
    if (t.startsWith("**")) parts.push(el("strong", {}, t.slice(2, -2)));
    else if (t.startsWith("`")) parts.push(el("code", {}, t.slice(1, -1)));
    else parts.push(el("em", {}, t.slice(1, -1)));
    last = m.index + t.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function renderMarkdown(md) {
  const out = [];
  let list = null;
  for (const raw of md.replace(/\r/g, "").split("\n")) {
    const line = raw.trim();
    const item = line.match(/^[-*+]\s+(.*)$/);
    if (item) {
      if (!list) { list = el("ul"); out.push(list); }
      list.append(el("li", {}, inlineMarkdown(item[1])));
      continue;
    }
    if (list && raw.match(/^\s{2,}\S/) && list.lastChild) {   // a list item continued on the next line
      list.lastChild.append(" ", ...inlineMarkdown(line));
      continue;
    }
    list = null;
    const head = line.match(/^#{1,6}\s+(.*)$/);
    if (head) out.push(el("h4", {}, inlineMarkdown(head[1])));
    else if (line) out.push(el("p", {}, inlineMarkdown(line)));
  }
  return el("div", { class: "release-notes" }, out);
}

function installButton(v, label, cls) {
  const button = el("button", { type: "button", class: cls }, label);
  button.addEventListener("click", () => installUpdate(v, button));
  return button;
}

async function installUpdate(v, button) {
  const older = v.state === "older";
  const question = older
    ? `Go back to version ${v.tag}? The app restarts afterwards. Your library isn't changed.` +
      (v.self_updating ? "" : ` ${v.tag} has no update page, so to come back you'd have to copy the files of a newer version over it by hand.`)
    : `Install version ${v.tag}? The app restarts afterwards. Your library isn't changed.`;
  if (!confirm(question)) return;
  updateError("");
  const buttons = [...document.querySelectorAll("#update-result button, #update-check")];
  buttons.forEach((b) => { b.disabled = true; });
  const label = button.textContent;
  button.textContent = "Installing…";
  let result;
  try {
    result = await sendJson("/api/update/install", { ref: v.tag });
  } catch (e) {
    buttons.forEach((b) => { b.disabled = false; });
    button.textContent = label;
    updateError("The update failed: " + e.message);
    return;
  }
  const progress = $("#update-progress");
  const lines = [el("p", {}, `Installed ${result.new} (${plural(result.changed.length, "file")} changed).`)];
  if (result.backup) lines.push(el("p", { class: "muted" }, `The old files are kept in ${result.backup}.`));
  if (result.needs_build && update.status.docker) {
    lines.push(el("p", { class: "form-error" }, "This update changes requirements.txt or the Dockerfile: in Container Manager choose Action > Build to finish it."));
  }
  $("#update-result").hidden = true;
  progress.hidden = false;
  if (!result.restart) {
    progress.replaceChildren(...lines);
    buttons.forEach((b) => { b.disabled = false; });
    return;
  }
  const waiting = el("p", {}, "Restarting the app…");
  progress.replaceChildren(el("div", { class: "update-box" }, ...lines, waiting));
  await new Promise((r) => setTimeout(r, 3000));
  for (let i = 0; i < 40; i++) {
    try {
      const res = await fetch("/api/update");
      // A version without an update page answers 404 once it runs.
      if (res.status === 404 || (res.ok && (await res.json()).installed === result.new)) { location.reload(); return; }
      if (res.status === 401) { location.href = "/login"; return; }
    } catch (e) { /* still restarting */ }
    await new Promise((r) => setTimeout(r, 2000));
  }
  waiting.textContent = "The app didn't come back by itself. Start it again (start.bat, or Start in Container Manager), then refresh this page.";
}

/* ---------- wiring ---------- */

function syncControls() {
  $("#sort").value = state.sort;
  $("#group").value = state.group;
  $("#layout").value = state.layout;
  $("#format").value = state.format;
  $("#order").textContent = state.sort === "title"
    ? (state.order === "asc" ? "A to Z" : "Z to A")
    : state.sort === "rating"
      ? (state.order === "desc" ? "Most stars first" : "Fewest stars first")
      : (state.order === "desc" ? "Newest first" : "Oldest first");
}

$("#sort").addEventListener("change", (e) => {
  remember("sort", e.target.value);
  remember("order", state.sort === "title" ? "asc" : "desc");
  syncControls(); loadBooks();
});
$("#order").addEventListener("click", () => {
  remember("order", state.order === "asc" ? "desc" : "asc");
  syncControls(); loadBooks();
});
$("#format").addEventListener("change", (e) => {
  remember("format", e.target.value);
  refresh();
});
$("#layout").addEventListener("change", (e) => {
  remember("layout", e.target.value);
  render();
});
$("#group").addEventListener("change", (e) => {
  remember("group", e.target.value);
  render();
});
let searchTimer;
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.q = e.target.value.trim(); loadBooks(); }, 200);
});
document.querySelectorAll(".sidebar a[data-view]").forEach((a) =>
  a.addEventListener("click", (e) => { e.preventDefault(); setView(a.dataset.view); }));

$("#upload-btn").addEventListener("click", () => $("#file-input").click());
$("#file-input").addEventListener("change", (e) => { uploadFiles(e.target.files); e.target.value = ""; });

let dragDepth = 0;
window.addEventListener("dragenter", (e) => { if (e.dataTransfer.types.includes("Files")) { dragDepth++; $("#drop-overlay").hidden = false; } });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("#drop-overlay").hidden = true; });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("#drop-overlay").hidden = true;
  if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
});

syncControls();
api("/api/config").catch(() => null).then((config) => {
  if (config) state.config = config;
  $("#logout").hidden = !state.config.password;
  refresh();
});
