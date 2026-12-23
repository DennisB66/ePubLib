"use strict";
// The reader page: /read/<id>. Uses epub.js to show the book in pages.

const bookId = location.pathname.split("/").pop();
const placeKey = `epublib:place:${bookId}`;
const sizeKey = "epublib:fontSize";
const widthKey = "epublib:pageWidth";
let fontSize = parseInt(localStorage.getItem(sizeKey) || "100", 10);
const PAGE_WIDTHS = ["600", "850", "1150"];
let pageWidth = localStorage.getItem(widthKey);
if (!PAGE_WIDTHS.includes(pageWidth)) pageWidth = "850";
const countKey = "epublib:pageCount";
let pageCount = localStorage.getItem(countKey) || "1";

const PAGE_GAP = 60;
const viewer = document.getElementById("viewer");
const progress = document.getElementById("progress");
let book = null;
let rendition = null;

function showError(text) {
  viewer.textContent = "";
  const p = document.createElement("p");
  p.id = "error";
  p.textContent = text;
  viewer.append(p);
  progress.textContent = "";
}

function updateProgress(loc) {
  if (!loc || !loc.start || !book.locations.length()) return;
  progress.textContent = Math.round(book.locations.percentageFromCfi(loc.start.cfi) * 100) + "%";
}

const prev = () => rendition && rendition.prev();
const next = () => rendition && rendition.next();
function onKey(e) {
  if (e.target.closest && e.target.closest("select")) return;
  if (e.key === "ArrowLeft" || e.key === "PageUp") prev();
  if (e.key === "ArrowRight" || e.key === "PageDown" || e.key === " ") next();
}

// Mouse wheel: scroll down for the next page, up for the previous one. One page per
// flick of the wheel; a touchpad's stream of small scrolls is added up first.
let wheelSum = 0;
let wheelLockedUntil = 0;
function onWheel(e) {
  if (e.ctrlKey) return;            // leave Ctrl+wheel for zooming the browser
  e.preventDefault();
  const now = Date.now();
  if (now < wheelLockedUntil) return;
  const delta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
  wheelSum += e.deltaMode === 1 ? delta * 40 : delta;   // lines -> pixels
  if (Math.abs(wheelSum) < 50) return;
  (wheelSum > 0 ? next : prev)();
  wheelSum = 0;
  wheelLockedUntil = now + 350;
}

// (Re)build the pages at the current size. epub.js does not reflow reliably when its box
// changes size, so after a change of page width or window size the pages are laid out anew
// at the same place in the book.
// Layouts run one after another, so quick changes of the menus can't overlap.
let layoutQueue = Promise.resolve();
function relayout() {
  layoutQueue = layoutQueue.then(layout).catch((e) => console.error(e));
  return layoutQueue;
}

async function layout() {
  const place = (rendition && rendition.currentLocation() && rendition.currentLocation().start)
    ? rendition.currentLocation().start.cfi
    : localStorage.getItem(placeKey) || undefined;
  if (rendition) rendition.destroy();
  viewer.textContent = "";
  // The chosen width is the width of one page, so two pages take twice the room.
  viewer.style.maxWidth = (Number(pageWidth) * Number(pageCount)) + "px";

  rendition = book.renderTo(viewer, {
    width: viewer.clientWidth, height: viewer.clientHeight, flow: "paginated",
    // "always" with minSpreadWidth 0 shows two pages side by side at any width.
    spread: pageCount === "2" ? "always" : "none", minSpreadWidth: 0,
    // A fixed margin between and around pages keeps a page equally wide with 1 or 2 pages.
    gap: PAGE_GAP,
  });
  // Some books set fixed widths; keep their text, images and tables inside the page.
  rendition.themes.default({
    "img, svg, video, table": { "max-width": "100% !important", "height": "auto !important" },
    "pre": { "white-space": "pre-wrap !important", "word-wrap": "break-word !important" },
  });
  rendition.themes.fontSize(fontSize + "%");
  rendition.on("keydown", onKey);
  // Wheel events inside the book page don't reach this page, so listen there too.
  rendition.hooks.content.register((contents) => {
    contents.window.addEventListener("wheel", onWheel, { passive: false });
  });
  let touchX = null;
  rendition.on("touchstart", (e) => { touchX = e.changedTouches[0].screenX; });
  rendition.on("touchend", (e) => {
    if (touchX === null) return;
    const dx = e.changedTouches[0].screenX - touchX;
    if (Math.abs(dx) > 50) (dx < 0 ? next : prev)();
    touchX = null;
  });
  rendition.on("relocated", (loc) => {
    localStorage.setItem(placeKey, loc.start.cfi);
    updateProgress(loc);
  });
  await rendition.display(place);
}

// If the app has a password and the login has expired, go to the login page.
async function get(url) {
  const r = await fetch(url);
  if (r.status === 401) { location.href = "/login"; throw new Error("Please log in"); }
  if (!r.ok) throw new Error("This book is not in the library.");
  return r;
}

async function start() {
  const info = await get(`/api/books/${bookId}`).then((r) => r.json());
  document.title = `${info.title} – ePubLib`;
  const titleEl = document.getElementById("book-title");
  titleEl.textContent = info.title;
  if (info.author_display) {
    const small = document.createElement("small");
    small.textContent = info.author_display;
    titleEl.append(small);
  }

  if (info.format === "pdf") {
    // PDFs are shown by the browser's own PDF viewer, which has its own page and zoom controls.
    document.body.classList.add("pdf");
    const frame = document.createElement("iframe");
    frame.className = "pdf-frame";
    frame.title = info.title;
    frame.src = `/api/books/${bookId}/file`;
    document.querySelector(".reader-main").replaceWith(frame);
    progress.remove();
    return;
  }

  const data = await get(`/api/books/${bookId}/file`).then((r) => r.arrayBuffer());
  book = ePub(data);
  await relayout();
  progress.textContent = "";
  book.locations.generate(1600).then(() => updateProgress(rendition.currentLocation()));

  // Contents menu
  const toc = document.getElementById("toc");
  const nav = await book.loaded.navigation;
  const addItems = (items, depth) => items.forEach((item) => {
    const opt = document.createElement("option");
    opt.value = item.href;
    opt.textContent = "\u00a0\u00a0".repeat(depth) + item.label.trim();
    toc.append(opt);
    if (item.subitems && item.subitems.length) addItems(item.subitems, depth + 1);
  });
  addItems(nav.toc, 0);
  toc.addEventListener("change", () => { if (toc.value) rendition.display(toc.value); toc.value = ""; });

  document.getElementById("prev").addEventListener("click", prev);
  document.getElementById("next").addEventListener("click", next);
  document.addEventListener("keydown", onKey);
  document.querySelector(".reader-main").addEventListener("wheel", onWheel, { passive: false });

  // Page width
  const widthSelect = document.getElementById("page-width");
  widthSelect.value = pageWidth;
  widthSelect.addEventListener("change", () => {
    pageWidth = widthSelect.value;
    localStorage.setItem(widthKey, pageWidth);
    relayout();
  });
  // One or two pages on the screen
  const countSelect = document.getElementById("page-count");
  countSelect.value = pageCount;
  countSelect.addEventListener("change", () => {
    pageCount = countSelect.value;
    localStorage.setItem(countKey, pageCount);
    relayout();
  });

  let resizeTimer;
  let lastSize = `${innerWidth}x${innerHeight}`;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (`${innerWidth}x${innerHeight}` === lastSize) return;
      lastSize = `${innerWidth}x${innerHeight}`;
      relayout();
    }, 250);
  });

  // Text size
  const setSize = (delta) => {
    fontSize = Math.min(200, Math.max(60, fontSize + delta));
    localStorage.setItem(sizeKey, fontSize);
    rendition.themes.fontSize(fontSize + "%");
  };
  document.getElementById("smaller").addEventListener("click", () => setSize(-10));
  document.getElementById("bigger").addEventListener("click", () => setSize(10));
}

start().catch((e) => showError("Could not open this book: " + (e && e.message ? e.message : e)));
