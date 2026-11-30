// The to-do list's page: renders the list from the app's API and keeps it live.

const SECTIONS = [
  { status: "waiting", label: "Waiting on you", empty: "Nothing waiting on you.", isAgents: true },
  { status: "working", label: "Agent working", empty: "No agent is working on anything right now.", isAgents: true },
  { status: "open", label: "Open", empty: "No open tasks. Add one above." },
  { status: "done", label: "Done", empty: "Nothing done yet." },
];
const PILL_TEXT = { waiting: "Waiting on you", working: "Agent working", open: "Open", done: "Done" };
const LIST_SVG = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M1 2h8M1 5h8M1 8h8" stroke="currentColor" stroke-width="1.4"/></svg>';
const PIN_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>';
const GEAR_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>';
const LINK_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
const TRASH_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/><path d="M9 7V4h6v3"/></svg>';
const CLOCK_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';
const BELL_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>';
const MIC_SVG = '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 1a2.5 2.5 0 0 0-2.5 2.5v4a2.5 2.5 0 0 0 5 0v-4A2.5 2.5 0 0 0 8 1zm-4.5 6.5a.75.75 0 0 1 1.5 0 3 3 0 0 0 6 0 .75.75 0 0 1 1.5 0 4.5 4.5 0 0 1-3.75 4.44V13.5H10a.75.75 0 0 1 0 1.5H6a.75.75 0 0 1 0-1.5h1.25v-1.56A4.5 4.5 0 0 1 3.5 7.5z"/></svg>';

// The icons a project can carry (the app's PROJECT_ICONS), each drawn as a line icon; a project with none shows the
// first letter of its name.
const PROJECT_ICONS = {
  home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/><path d="M10 20v-6h4v6"/>',
  briefcase: '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M3 13h18"/>',
  plane: '<path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
  cart: '<circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6"/>',
  heart: '<path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>',
  star: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
  music: '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
  camera: '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
  utensils: '<path d="M6 2v20"/><path d="M3 2v6a3 3 0 0 0 6 0V2"/><path d="M18 2c-2.5 3-3 7-3 11h3v9"/>',
  leaf: '<path d="M20 4C10 4 4 10 4 18c0 1 .2 2 .5 2.5C9 21 20 18 20 4z"/><path d="M4.5 20.5C8 15 13 11 18 8"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>',
  gift: '<polyline points="20 12 20 22 4 22 4 12"/><rect x="2" y="7" width="20" height="5"/><line x1="12" y1="22" x2="12" y2="7"/><path d="M12 7H7.5a2.5 2.5 0 0 1 0-5C11 2 12 7 12 7z"/><path d="M12 7h4.5a2.5 2.5 0 0 0 0-5C13 2 12 7 12 7z"/>',
  wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  flag: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" y1="22" x2="4" y2="15"/>',
  paw: '<circle cx="12" cy="4.5" r="2"/><circle cx="6" cy="8" r="2"/><circle cx="18" cy="8" r="2"/><path d="M12 11c-3 0-6 3-6 6a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3c0-3-3-6-6-6z"/>',
};
const ICON_WRAP = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
// The project the page shows is kept on this device, and in the address (?project=<id>) for a link.
const PROJECT_KEY = "mlem-project";

const state = {
  tasks: [],
  version: null,
  selectedId: null,
  detail: null,
  detailKey: "",
  detailStale: false,
  collapsed: new Set(["done"]),
  drafts: new Map(),
  // What the owner is editing in the detail: { kind: "event", taskId, eventId, text } or { kind: "said", taskId, text }.
  editing: null,
  markingSeen: new Set(),
  // The label the list is narrowed to, and the task whose label box is open.
  labelFilter: null,
  addingLabelTo: null,
  // Whether the task a ?task=<id> link names has been shown (only on the first load).
  linkedShown: false,
  // The sticky note a link names (?note=<id>), shown on its board once the page has loaded.
  linkedNote: null,
  // The row a link opened, glowing for a moment: its id, and when the glow began.
  linkedGlow: null,
  // What the add box adds: a task (or items on a list, when it says so) or a list.
  addKind: "task",
  // The list whose "Add an item" box should take the focus when its detail next draws.
  focusItemBoxOf: null,
  // What the page shows: the tasks, or the shared board as its sticky notes ("notes") or its whiteboard.
  view: "tasks",
  // The task (or list) whose own board shows over the tasks, when one does.
  taskBoard: null,
  // The settings window: whose (a task's id, a project's id, or neither for mlem's own), the section showing, and
  // where mlem's own were left.
  settingsTask: null,
  settingsProject: null,
  settingsSection: null,
  mainSettingsSection: null,
  // The board settings of the project showing (its notes_on_whiteboard and what it lets agents do on its board).
  settings: { notes_on_whiteboard: true },
  // Every project (GET /api/projects), the one the page shows, and the one the add box adds to (the shown one unless
  // another was picked from its dropdown).
  projects: [],
  projectId: null,
  addProjectId: null,
  // On the projects page: the project whose colour and icon are open to change.
  // The project whose colour, icon and short code are open in the Appearance window.
  appearanceOf: null,
  // The search box: what was found for what is typed, and which hit the arrow keys are on.
  searchHits: [],
  searchIndex: -1,
  // What of the open task's project its details were last drawn with (its name and its say on agents).
  detailProjectKey: "",
  // Whether the list was last drawn for a project that keeps agents out (and so without the agents' sections).
  listKeepsAgentsOut: false,
  // What the add box read as when the task is for (shown beside what is typed), and whether the owner asked to keep
  // the words as typed instead.
  addWhen: null,
  addKeepWords: false,
  // The owner's time zone, as the list last said.
  timeZone: null,
};

// -- helpers ----------------------------------------------------------------

// Under a workspace theme a plain <button>, text <input> or <textarea> takes the theme's look. A .btn does (a primary
// or danger one as the theme's primary or destructive button), and so do the add, notes and invite boxes; every other
// button (a checkbox, a chip, the switch, a link-like action) and the borderless boxes inside mlem's own frames are
// marked as a part of mlem's own, which the theme's look for plain controls leaves alone.
const OWN_PART = "todo.control";

function dressButton(button) {
  if (!button.classList.contains("btn")) button.dataset.part = OWN_PART;
  else if (button.classList.contains("primary")) button.dataset.variant = "primary";
  else if (button.classList.contains("danger")) button.dataset.variant = "destructive";
}

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "html") el.innerHTML = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  if (tag === "button") dressButton(el);
  return el;
}

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = response.headers.get("content-type")?.includes("application/json") ? await response.json() : null;
  if (!response.ok) throw new Error(data?.detail || `${method} ${path} failed (${response.status})`);
  return data;
}

function showBanner(message) {
  const banner = document.getElementById("banner");
  banner.textContent = message;
  banner.hidden = !message;
  if (message) setTimeout(() => { if (banner.textContent === message) banner.hidden = true; }, 6000);
}

async function act(promise) {
  try {
    return await promise;
  } catch (error) {
    showBanner(error.message);
    return null;
  }
}

function formatTime(iso) {
  if (!iso) return "";
  // In the owner's time zone, as a task's day and time are (dayKey and momentClock, below).
  const time = momentClock(iso);
  const key = dayKey(new Date(iso));
  const days = Math.round((Date.parse(todayKey()) - Date.parse(key)) / 86400000);
  if (days <= 0) return `Today ${time}`;
  if (days === 1) return `Yesterday ${time}`;
  if (days < 7) return `${dateOfKey(key).toLocaleDateString([], { weekday: "short" })} ${time}`;
  return `${dateOfKey(key).toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}

function copyButton(text, id = null) {
  const button = h("button", { class: "btn", id }, "Copy");
  button.addEventListener("click", async () => {
    await copyText(text);
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  });
  return button;
}

// The page in mlem's own app on a Mac, which puts a few things of its own on the page (window.mlemMac).
const IN_MAC_APP = Boolean(window.mlemMac);

// Put text on the clipboard: through mlem's Mac app when the page is in it, else the page's own way, else the old
// way when the page may not use the clipboard itself (an older browser).
async function copyText(text) {
  if (IN_MAC_APP) return window.mlemMac.copy(text);
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = h("textarea", { "aria-hidden": "true", style: "position:fixed;top:0;left:0;opacity:0" });
    area.value = text;
    document.body.append(area);
    area.select();
    const isCopied = document.execCommand("copy");
    area.remove();
    return isCopied;
  }
}

// -- links: every task, list, sticky note and project has one (/open/<kind>/<id> at mlem's address), which opens mlem
// on it, in Imbue Studio when Studio shows the workspace

function linkTo(kind, id, link) {
  return link || `${location.origin}/open/${kind}/${id}`;
}

function taskLink(task) {
  return linkTo(task.kind === "list" ? "list" : "task", task.id, task.link);
}

async function copyLink(link, what) {
  const isCopied = await copyText(link);
  showToast(isCopied ? `Copied the link to ${what}` : `Could not copy; the link is ${link}`);
}

function linkButton(task) {
  const what = task.kind === "list" ? "list" : "task";
  return h("button", {
    type: "button", class: "icon-btn", id: "detail-link", html: LINK_SVG,
    "aria-label": `Copy this ${what}'s link`, title: `Copy this ${what}'s link: it opens it in mlem`,
    onclick: () => copyLink(taskLink(task), `“${task.title}”`),
  });
}

// The link to a piece or concept on a project's whiteboard (at mlem's shared address when the workspace is shared):
// the page opens on that board, brought to it and with it selected.
function whiteboardLink(projectId, shapeId) {
  const projectLink = projectById(projectId)?.link;
  const origin = projectLink ? new URL(projectLink).origin : location.origin;
  return `${origin}/?${new URLSearchParams({ project: String(projectId), view: "whiteboard", shapes: shapeId })}`;
}

// What a link names, when the page was opened from one: /open/task/<id>, /open/list/<id>, /open/note/<id> or
// /open/project/<id>.
const OPEN_LINK = /^\/open\/(task|list|note|project|graph)\/(\d+)\/?$/;

function linkedTarget() {
  const match = OPEN_LINK.exec(location.pathname);
  return match ? { kind: match[1], id: Number(match[2]) } : null;
}

// Where the page shows what a link names: a task or list as the open task, a note on its board, a project showing.
function pagePathOf(target) {
  if (target.kind === "project") return `/?project=${target.id}`;
  if (target.kind === "graph") return `/?project=${target.id}&view=graph`;
  if (target.kind === "note") return `/?view=notes&note=${target.id}`;
  return `/?task=${target.id}`;
}

// A phone or a tablet: Imbue Studio is not there, so a link opens here.
function isHandheld() {
  return /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent) || navigator.maxTouchPoints > 1;
}

// A link opened in a browser on a computer goes to mlem's app on the owner's Mac when it is open (the browser hands
// it the link), else to Imbue Studio when a Studio window shows the workspace: mlem's window there opens on it, and
// the browser is asked to switch to Studio. Inside Studio (this page in its window), in the Mac app, on a phone, or
// with neither to show it, the page shows it here. Answers whether it went elsewhere.
async function handOver(target) {
  if (window.top !== window || IN_MAC_APP || isHandheld()) return false;
  const handedKey = `mlem-handed:${location.pathname}`;
  if (sessionStorage.getItem(handedKey)) return false;
  const macs = await fetch("/api/macs").then((response) => (response.ok ? response.json() : null)).catch(() => null);
  const openMac = macs?.macs?.find((mac) => mac.is_open);
  if (openMac) {
    const appLink = `mlem://open/${target.kind}/${target.id}`;
    sessionStorage.setItem(handedKey, "1");
    showHanded({
      title: "Opened in mlem on your Mac", text: `mlem's app on ${openMac.device} shows it.`,
      switchLabel: "Open it in mlem again", switchTo: appLink, path: pagePathOf(target),
    });
    location.href = appLink;
    return true;
  }
  let answer = null;
  try {
    const response = await fetch("/api/show", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: target.kind, id: target.id }),
    });
    answer = response.ok ? await response.json() : null;
  } catch {
    answer = null;
  }
  if (!answer?.shown) return false;
  sessionStorage.setItem(handedKey, "1");
  showHanded({
    title: "Opened in Imbue Studio", text: "mlem shows it in your Imbue Studio window.",
    switchLabel: "Switch to Imbue Studio", switchTo: "imbue-studio://", path: answer.path,
  });
  location.href = "imbue-studio://";
  return true;
}

function showHanded({ title, text, switchLabel, switchTo, path }) {
  document.body.replaceChildren(h("main", { class: "handed", id: "handed" },
    h("h1", {}, title),
    h("p", {}, text),
    h("div", { class: "handed-actions" },
      h("button", { class: "btn primary", "data-variant": "primary", id: "handed-switch", onclick: () => { location.href = switchTo; } }, switchLabel),
      h("button", { class: "btn", id: "handed-here", onclick: () => location.replace(path) }, "Show it here instead"),
    ),
  ));
}

// What a link opened glows for a moment, so the eye finds it: a task's or list's row (one drawn again meanwhile
// carries on where the glow was), or a sticky note on its board.
const LINKED_GLOW_MS = 2400;

function linkedClass(id) {
  const glow = state.linkedGlow;
  return glow && glow.id === id && performance.now() - glow.at < LINKED_GLOW_MS ? " linked" : "";
}

function linkedStyle(id) {
  return linkedClass(id) ? `animation-delay:-${Math.round(performance.now() - state.linkedGlow.at)}ms` : null;
}

function glowNote(id, triesLeft = 25) {
  const el = document.querySelector(`.tl-shape[data-shape-id="shape:note-${id}"], .sticky[data-id="${id}"]`);
  if (!el) {
    if (triesLeft > 0) setTimeout(() => glowNote(id, triesLeft - 1), 200);
    return;
  }
  el.classList.add("linked");
  setTimeout(() => el.classList.remove("linked"), LINKED_GLOW_MS + 200);
}

function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

// -- projects -----------------------------------------------------------------

function projectById(id) {
  return state.projects.find((project) => project.id === id);
}

function defaultProject() {
  return state.projects.find((project) => project.is_default) || state.projects[0];
}

// The project the page shows (the default one until another is picked, or when the picked one is gone).
function currentProject() {
  return projectById(state.projectId) || defaultProject();
}

// A project's mark: its icon (or its first letter) on a disc of its colour.
function projectGlyph(project, extraClass = "") {
  const icon = PROJECT_ICONS[project.icon];
  return h("span", {
    class: `project-glyph ${extraClass}`.trim(), "data-note-color": project.color, "aria-hidden": "true",
    html: icon ? `${ICON_WRAP}${icon}</svg>` : "",
  }, icon ? null : (project.name.trim()[0] || "?").toUpperCase());
}

// A project's changes not yet saved, by its id, and the save of each project under way. What the app sends while a
// change is being saved is shown with the change over it, so a pick never flicks back to what it was.
const unsavedProjects = new Map();
const projectSaves = new Map();

function withUnsaved(projects) {
  return projects.map((project) => unsavedProjects.has(project.id) ? { ...project, ...unsavedProjects.get(project.id) } : project);
}

async function loadProjects() {
  if (state.etch === undefined) state.etch = await api("GET", "/api/etch").catch(() => null);
  const data = await api("GET", "/api/projects").catch(() => null);
  if (data) applyProjects(withUnsaved(data.projects));
  return data;
}

function applyProjects(projects) {
  state.projects = projects;
  // The project showing is gone (deleted from another screen): the default one shows instead.
  const isGone = state.projectId !== null && !projectById(state.projectId);
  if (isGone) state.projectId = null;
  if (!projectById(state.addProjectId)) state.addProjectId = state.projectId;
  const project = currentProject();
  if (project) applySettings(project);
  renderProjectChip();
  renderAddProject();
  if (document.getElementById("projects").classList.contains("show")) renderProjects();
  if (state.appearanceOf !== null && !isEditingAppearance()) renderAppearance();
  if (state.settingsProject !== null && document.getElementById("settings").classList.contains("show") && !isEditingSettings()) {
    if (projectById(state.settingsProject)) redrawSettings();
    else closeOverlay("settings");
  }
  // A project's name or its say on agents shows in a task's details: drawn again when that changed (and only then,
  // so a box the owner is about to type in is left alone).
  const detailKey = state.detail ? detailProjectKey(state.detail) : "";
  if (state.detail && detailKey !== state.detailProjectKey && !isEditingDetail()) {
    if (document.activeElement?.id === "add-item" && state.detail.kind === "list") state.focusItemBoxOf = state.detail.id;
    renderDetail();
  }
  state.detailProjectKey = detailKey;
  if (projectKeepsAgentsOut() !== state.listKeepsAgentsOut) renderList();
  if (isGone && project) setProject(project.id);
}

// What of a task's project shows in its details.
function detailProjectKey(task) {
  const project = projectById(task.project_id);
  return project ? [project.name, project.agents_may_connect, project.agents_on_tasks, project.agents_on_lists].join("\u0000") : "";
}

// A project's name and its short code side by side; the stylesheet shows the code in place of the name where the
// screen is narrow.
function projectNaming(project) {
  return [h("span", { class: "project-name" }, project.name), h("span", { class: "project-code", "aria-hidden": "true" }, project.code)];
}

// The chip in the header: the project showing, which opens the projects page. Switching gives it a short pulse.
function renderProjectChip(withCue = false) {
  const project = currentProject();
  const chip = document.getElementById("project-chip");
  if (!project) return;
  chip.replaceChildren(projectGlyph(project), ...projectNaming(project), h("span", { class: "chev-d" }));
  chip.title = `Project: ${project.name}. Every project, and switching between them`;
  chip.dataset.projectId = project.id;
  if (withCue) {
    chip.classList.remove("cue");
    void chip.offsetWidth;
    chip.classList.add("cue");
  }
}

// Show another project: its tasks, lists and board take the place of the one showing, and the page says so.
async function setProject(id, { isQuiet = false } = {}) {
  const project = projectById(id);
  if (!project) return;
  const isChanged = id !== state.projectId;
  state.projectId = id;
  state.addProjectId = id;
  localStorage.setItem(PROJECT_KEY, String(id));
  const url = new URL(location.href);
  if (project.is_default) url.searchParams.delete("project");
  else url.searchParams.set("project", String(id));
  history.replaceState(history.state, "", url);
  renderProjectChip(isChanged);
  renderAddProject();
  if (!isChanged) return;
  state.labelFilter = null;
  state.selectedId = null;
  state.detail = null;
  state.detailKey = "";
  state.editing = null;
  state.addingLabelTo = null;
  state.collapsed = new Set(["done"]);
  document.body.classList.remove("show-detail");
  // The task open in the last project leaves the details at once; the list redraws them only when mlem changed,
  // and a switch changes nothing, so the new project's first task is loaded here.
  renderDetail();
  applySettings(project);
  switchSharedBoard(id);
  stopLiveWait();
  await refresh();
  if (state.projectId === id) await loadDetail();
  if (graph.isOpen && state.projectId === id) openGraph();
  if (isBoardShown()) await act(showBoard());
  if (!isQuiet) showToast(`Now in ${project.name}`, null, undefined, PROJECT_NOTE_SHOWN_MS);
}

// -- the projects page

function openProjects() {
  renderProjects();
  document.getElementById("projects").classList.add("show");
  setTimeout(() => document.getElementById("new-project-name")?.focus(), 0);
}

function renderProjects() {
  const body = document.getElementById("projects-body");
  const name = h("input", { id: "new-project-name", class: "text-input", "data-part": OWN_PART, placeholder: "A new project: Japan, Cooking, Work...", maxlength: "80", autocomplete: "off" });
  const add = async () => {
    const value = name.value.trim();
    if (!value) return;
    name.disabled = true;
    const made = await act(api("POST", "/api/projects", { name: value, color: NOTE_COLORS[(state.projects.length + 4) % NOTE_COLORS.length] }));
    name.disabled = false;
    if (!made) return;
    name.value = "";
    await loadProjects();
    openAppearance(made.id);
  };
  name.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); add(); } });
  body.replaceChildren(
    h("p", { class: "projects-intro" }, "Each project has its own tasks, lists, sticky notes and whiteboard, and its own say on what agents may do there. Click a project to switch to it."),
    h("div", { class: "projects-new copy-row" }, name, h("button", { class: "btn primary", id: "new-project-add", onclick: add }, "Add project")),
    h("div", { class: "project-grid", id: "project-grid" }, state.projects.map((project) => renderProjectCard(project))),
  );
}

// A project's name, written over in place; Enter or leaving it saves.
function editableProjectName(project) {
  const name = h("h3", { class: "project-card-name", contenteditable: "true", spellcheck: "false", title: "Click to rename" }, project.name);
  const save = () => {
    const value = name.textContent.trim();
    if (value && value !== project.name) changeProject(project, { name: value });
    else name.textContent = project.name;
  };
  name.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); name.blur(); } });
  name.addEventListener("blur", save);
  return name;
}

function renderProjectLabels(project) {
  const row = h("div", { class: "d-labels project-labels" });
  for (const label of project.labels) {
    row.append(h("span", { class: `label-chip ${labelColour(label)}`, "data-label": label }, label,
      h("button", {
        class: "label-x", title: `Remove ${label}`, "aria-label": `Remove ${label}`,
        onclick: () => changeProject(project, { labels: project.labels.filter((other) => other !== label) }),
      }, "×")));
  }
  const input = h("input", { class: "label-input", "data-part": OWN_PART, placeholder: "+ label", title: "Add a label, like travel or japan", "aria-label": `Add a label to ${project.name}`, maxlength: "30" });
  const finish = () => {
    const value = input.value.trim();
    input.value = "";
    if (value && !project.labels.some((label) => label.toLowerCase() === value.toLowerCase())) changeProject(project, { labels: [...project.labels, value] });
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); finish(); }
    if (event.key === "Escape") { event.preventDefault(); input.value = ""; input.blur(); }
  });
  input.addEventListener("blur", finish);
  row.append(input);
  return row;
}

// A project's short code, written over in its box; Enter or leaving it saves, and an empty box makes one from the name.
function projectCodeField(project) {
  const input = h("input", {
    class: "text-input project-code-input", "data-part": OWN_PART, maxlength: "4", autocomplete: "off", spellcheck: "false",
    "aria-label": `Short code for ${project.name}`, placeholder: project.code_by_owner ? "From name" : project.code,
  });
  input.value = project.code_by_owner ? project.code : "";
  const save = () => {
    const value = input.value.trim().toUpperCase();
    const before = project.code_by_owner ? project.code : "";
    if (value !== before) changeProject(project, { code: value });
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); input.blur(); } });
  input.addEventListener("blur", save);
  return h("div", { class: "project-code-row" },
    input,
    h("span", { class: "muted" }, "Up to 4 letters, shown in place of the name on small screens. Leave it empty to make one from the name."));
}

// -- a project's appearance: its colour, icon and short code, in a window of its own over the projects page. A change
// is saved as it is made, and the window shows the project as it now looks.

function openAppearance(projectId) {
  state.appearanceOf = projectId;
  renderAppearance();
  document.getElementById("appearance").classList.add("show");
  document.getElementById("close-appearance").focus();
}

function closeAppearance() {
  closeOverlay("appearance");
  state.appearanceOf = null;
}

function renderAppearance() {
  const project = projectById(state.appearanceOf);
  if (!project) {
    closeAppearance();
    return;
  }
  const part = (title, ...children) => h("section", { class: "appearance-part" }, h("h3", {}, title), ...children);
  const body = document.getElementById("appearance-body");
  // The icon picked is drawn in the project's colour, as on its card.
  body.dataset.noteColor = project.color;
  body.replaceChildren(
    h("div", { class: "appearance-preview" },
      projectGlyph(project, "big"),
      h("div", { class: "appearance-preview-text" },
        h("div", { class: "appearance-name" }, project.name),
        h("span", { class: "code-badge", title: "Its short code" }, project.code))),
    part("Colour", h("div", { class: "color-dots", role: "group", "aria-label": "Project colour" }, NOTE_COLORS.map((color) => h("button", {
      class: "sticky-swatch", "data-note-color": color, title: colorName(color), "aria-label": colorName(color),
      "aria-pressed": String(color === project.color), onclick: () => changeProject(project, { color }),
    })))),
    part("Icon", h("div", { class: "icon-grid", role: "group", "aria-label": "Project icon" },
      h("button", {
        class: "icon-pick" + (project.icon ? "" : " on"), title: "Its first letter", "aria-label": "Its first letter",
        "aria-pressed": String(!project.icon), onclick: () => changeProject(project, { icon: "" }),
      }, (project.name.trim()[0] || "?").toUpperCase()),
      Object.entries(PROJECT_ICONS).map(([icon, svg]) => h("button", {
        class: "icon-pick" + (project.icon === icon ? " on" : ""), title: icon, "aria-label": icon, "data-icon": icon,
        "aria-pressed": String(project.icon === icon), html: `${ICON_WRAP}${svg}</svg>`, onclick: () => changeProject(project, { icon }),
      })),
    )),
    part("Short code", projectCodeField(project)),
  );
}

// The short code being typed is left as it is while the projects come in again; it is saved when it is left.
function isEditingAppearance() {
  return document.getElementById("appearance").contains(document.activeElement) && document.activeElement.matches("input");
}

document.getElementById("close-appearance").addEventListener("click", closeAppearance);

// What is in a project, each part kept whole on its line. A whiteboard is said to be in use, not counted: a count of
// the strokes and shapes on it says nothing.
function projectCounts(project) {
  const bits = [];
  if (project.tasks_open) bits.push(plural(project.tasks_open, "open task"));
  if (project.lists_open) bits.push(plural(project.lists_open, "list"));
  if (project.notes_total) bits.push(plural(project.notes_total, "sticky note"));
  if (project.drawn_total) bits.push("whiteboard in use");
  if (!bits.length) bits.push(project.tasks_total ? "Everything done" : "Empty");
  return bits.flatMap((bit, index) => [index ? " · " : null, h("span", { class: "count-bit" }, bit)]);
}

// A project's card: its icon (which opens it), its name (written over in place), its short code, whether it is the
// default or the one showing, its labels and what is in it; then a footer to open it, change how it looks, and reach
// its settings. Deleting is the bin in the corner, on every project but the default.
function renderProjectCard(project) {
  const isCurrent = project.id === state.projectId;
  const open = async () => {
    closeOverlay("projects");
    await setProject(project.id);
  };
  const glyph = projectGlyph(project, "big");
  glyph.setAttribute("aria-hidden", "false");
  return h("div", { class: "project-card" + (isCurrent ? " current" : ""), "data-project-id": project.id, "data-note-color": project.color },
    h("div", { class: "project-card-head" },
      h("button", { class: "project-open", title: isCurrent ? `${project.name} is showing` : `Switch to ${project.name}`, "aria-label": `Switch to ${project.name}`, onclick: open }, glyph),
      h("div", { class: "project-card-title" },
        editableProjectName(project),
        h("div", { class: "project-badges" },
          h("span", { class: "code-badge", title: "Its short code, shown in place of its name on small screens" }, project.code),
          project.is_default ? h("span", { class: "default-badge", title: "The default project is always here and cannot be deleted" }, "Default") : null,
        ),
      ),
      isCurrent ? h("span", { class: "current-badge" }, "Showing") : null,
      project.is_default ? null : h("button", {
        class: "project-delete", title: `Delete ${project.name}`, "aria-label": `Delete ${project.name}`, html: TRASH_SVG,
        onclick: () => deleteProject(project),
      }),
    ),
    renderProjectLabels(project),
    h("div", { class: "project-counts muted" }, projectCounts(project)),
    h("div", { class: "project-actions" },
      isCurrent ? null : h("button", { class: "btn primary project-switch", onclick: open }, "Open"),
      h("button", { class: "btn project-look-toggle", "aria-haspopup": "dialog", onclick: () => openAppearance(project.id) }, "Appearance"),
      h("button", { class: "btn project-page", onclick: () => { closeOverlay("projects"); openSettings("page", null, project.id); } }, "Page"),
      h("button", { class: "btn project-settings", onclick: () => { closeOverlay("projects"); openSettings("agents", null, project.id); } }, "Settings"),
      openInEtch(project, null, "project-etch"),
      h("button", {
        class: "icon-btn project-link", html: LINK_SVG, "aria-label": `Copy ${project.name}'s link`,
        title: `Copy ${project.name}'s link: it opens mlem on this project`,
        onclick: () => copyLink(linkTo("project", project.id, project.link), project.name),
      }),
    ),
  );
}

// A change to a project shows the moment it is made: the window, its card, the chip and the add box are drawn as
// changed while it is saved, and the saved project takes its place when the app answers (or, when it cannot, the
// project as the app has it, with a note of what went wrong). A project's changes are sent one after another, so they
// are saved in the order made. A short code left empty is made from the name by the app, and shows once it answers.
async function changeProject(project, changes) {
  const shown = { ...changes };
  if ("code" in shown) {
    if (shown.code) Object.assign(shown, { code: shown.code.toUpperCase(), code_by_owner: true });
    else delete shown.code;
  }
  const pending = { ...unsavedProjects.get(project.id), ...shown };
  unsavedProjects.set(project.id, pending);
  applyProjects(withUnsaved(state.projects));
  const saving = (projectSaves.get(project.id) ?? Promise.resolve()).then(() => act(api("PATCH", `/api/projects/${project.id}`, changes)));
  projectSaves.set(project.id, saving);
  const updated = await saving;
  if (projectSaves.get(project.id) === saving) projectSaves.delete(project.id);
  if (unsavedProjects.get(project.id) === pending) unsavedProjects.delete(project.id);
  if (updated) applyProjects(withUnsaved(state.projects.map((other) => other.id === updated.id ? updated : other)));
  else await loadProjects();
}

// What deleting a project takes with it: the owner is told what is still in it, and that it cannot be undone.
function deleteProjectQuestion(project) {
  const still = [];
  if (project.tasks_open) still.push(`${plural(project.tasks_open, "task")} not done`);
  if (project.lists_open) still.push(`${plural(project.lists_open, "list")} not done`);
  if (project.notes_total) still.push(plural(project.notes_total, "sticky note"));
  if (project.drawn_total) still.push("drawings on its whiteboard");
  let question = `Delete the project “${project.name}”?`;
  if (still.length) question += `\n\nIt still has ${still.join(", ")}. All of it is deleted with the project.`;
  else if (project.tasks_total) question += `\n\nIts ${plural(project.tasks_total, "finished task")} go with it.`;
  return question + "\n\nThis cannot be undone.";
}

// What is in the project right now, for a warning that is up to date; the page's copy when the app cannot be asked.
async function freshProject(project) {
  return (await api("GET", `/api/projects/${project.id}`).catch(() => null)) || project;
}

async function deleteProject(project) {
  if (project.is_default) return;
  project = await freshProject(project);
  if (!confirm(deleteProjectQuestion(project))) return;
  if (!await act(api("DELETE", `/api/projects/${project.id}`))) return;
  // Loading the projects again finds the one showing gone, when it was, and shows the default one.
  await loadProjects();
  showToast(`Deleted the project “${project.name}”`);
}

function purgeProjectQuestion(project) {
  const open = [];
  if (project.tasks_open) open.push(`${plural(project.tasks_open, "task")} not done`);
  if (project.lists_open) open.push(`${plural(project.lists_open, "list")} not done`);
  let question = `Purge “${project.name}”? Every task and list in it, its sticky notes and everything on its whiteboard are deleted. The project itself stays, empty.`;
  if (open.length) question += `\n\nIt still has ${open.join(" and ")}.`;
  return question + "\n\nThis cannot be undone.";
}

async function purgeProject(project) {
  project = await freshProject(project);
  if (!confirm(purgeProjectQuestion(project))) return;
  const purged = await act(api("POST", `/api/projects/${project.id}/purge`));
  if (!purged) return;
  await loadProjects();
  if (state.projectId === project.id) await refresh();
  redrawSettings();
  showToast(`Purged “${project.name}”`);
}

document.getElementById("project-chip").addEventListener("click", openProjects);
document.getElementById("project-chip").addEventListener("contextmenu", openProjectChipMenu);
document.getElementById("close-projects").addEventListener("click", () => closeOverlay("projects"));

// -- the add box's project: the one showing, or another picked from the dropdown at the end of the box

function renderAddProject() {
  const button = document.getElementById("add-project");
  const project = projectById(state.addProjectId) || currentProject();
  if (!project) return;
  const isElsewhere = project.id !== state.projectId;
  button.replaceChildren(projectGlyph(project, "small"), ...projectNaming(project), h("span", { class: "chev-d" }));
  button.classList.toggle("elsewhere", isElsewhere);
  button.dataset.projectId = project.id;
  button.title = isElsewhere ? `Adds to ${project.name}, not the project showing. Click to pick another.` : `Adds to ${project.name}. Click to add to another project instead.`;
}

// The add box's dropdown: a box at its top narrows the projects to those whose name, short code or label holds what is
// typed; the arrow keys and Enter pick one as a click does. The box takes the cursor only where there is a keyboard to
// type with, so on a phone the list is not hidden under one that pops up.
function showProjectPicker(anchor) {
  closeMenu();
  const chosen = state.addProjectId ?? state.projectId;
  const find = h("input", {
    class: "picker-find", "data-part": OWN_PART, type: "search", placeholder: "Find a project", "aria-label": "Find a project",
    autocomplete: "off", spellcheck: "false", maxlength: "80", role: "combobox", "aria-controls": "picker-list", "aria-expanded": "true",
  });
  const list = h("div", { class: "picker-list", id: "picker-list", role: "listbox", "aria-label": "Projects" });
  const menu = h("div", { class: "menu project-picker", id: "menu" }, h("div", { class: "picker-find-row" }, find), list);
  let shown = [];
  let active = 0;
  const pick = (project) => {
    closeMenu();
    state.addProjectId = project.id;
    renderAddProject();
    document.getElementById("add-input").focus();
  };
  const draw = () => {
    const query = find.value.trim().toLowerCase();
    shown = state.projects.filter((project) => !query || [project.name, project.code, ...project.labels].some((text) => text.toLowerCase().includes(query)));
    active = Math.min(active, Math.max(shown.length - 1, 0));
    find.setAttribute("aria-activedescendant", shown.length ? `picker-option-${active}` : "");
    list.replaceChildren(...(shown.length ? shown.map((project, index) => h("button", {
      type: "button", role: "option", id: `picker-option-${index}`, "data-project-id": project.id,
      class: "menu-item picker-option" + (project.id === chosen ? " on" : "") + (index === active ? " active" : ""),
      "aria-selected": String(project.id === chosen),
      onmousedown: (event) => event.preventDefault(),
      onmouseenter: () => { active = index; for (const option of list.children) option.classList.toggle("active", option.id === `picker-option-${index}`); },
      onclick: () => pick(project),
    }, projectGlyph(project, "small"), h("span", { class: "picker-name" }, project.name),
      project.id === state.projectId ? h("span", { class: "picker-note" }, "showing") : null,
    )) : [h("div", { class: "picker-empty" }, `No project matches “${find.value.trim()}”`)]));
  };
  find.addEventListener("input", () => { active = 0; draw(); });
  find.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (shown.length) active = (active + (event.key === "ArrowDown" ? 1 : shown.length - 1)) % shown.length;
      draw();
      list.querySelector(".active")?.scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (shown[active]) pick(shown[active]);
    } else if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu();
      anchor.focus();
    }
  });
  active = Math.max(0, state.projects.findIndex((project) => project.id === chosen));
  draw();
  menu.style.minWidth = `${Math.max(240, anchor.getBoundingClientRect().width)}px`;
  document.body.append(menu);
  placeMenu(menu, anchor);
  list.querySelector(".active")?.scrollIntoView({ block: "nearest" });
  if (matchMedia("(pointer: fine)").matches) find.focus();
}

document.getElementById("add-project").addEventListener("click", (event) => showProjectPicker(event.currentTarget));

// The add box is one field round the words typed and the project they go to: a click on its blank part (or on "in")
// puts the cursor in the words.
document.getElementById("add-field").addEventListener("click", (event) => {
  if (!event.target.closest("#add-project")) document.getElementById("add-input").focus();
});

// -- search ---------------------------------------------------------------------

const KIND_TEXT = { project: "Project", task: "Task", list: "List", label: "Label", note: "Note" };
const searchInput = document.getElementById("search-input");
const searchResults = document.getElementById("search-results");
let searchTimer = null;
let searchSequence = 0;

function hideSearch() {
  searchResults.hidden = true;
  searchInput.setAttribute("aria-expanded", "false");
  state.searchHits = [];
  state.searchIndex = -1;
}

async function runSearch(query) {
  const sequence = ++searchSequence;
  const data = await api("GET", `/api/search?q=${encodeURIComponent(query)}`).catch(() => null);
  if (sequence !== searchSequence || !data || searchInput.value.trim() !== query) return;
  state.searchHits = data.hits;
  state.searchIndex = data.hits.length ? 0 : -1;
  renderSearch(query);
}

function renderSearch(query) {
  searchResults.hidden = false;
  searchInput.setAttribute("aria-expanded", "true");
  if (!state.searchHits.length) {
    searchResults.replaceChildren(h("div", { class: "search-empty" }, `Nothing found for “${query}”`));
    return;
  }
  searchResults.replaceChildren(...state.searchHits.map((hit, index) => h("button", {
    type: "button", class: "search-hit" + (index === state.searchIndex ? " active" : ""), role: "option", "data-kind": hit.kind,
    "aria-selected": String(index === state.searchIndex), id: `search-hit-${index}`,
    onmousedown: (event) => event.preventDefault(),
    onclick: () => goToHit(hit),
    onpointerenter: () => { state.searchIndex = index; markSearchActive(); },
  },
    h("span", { class: `hit-kind kind-${hit.kind}` }, KIND_TEXT[hit.kind]),
    h("span", { class: "hit-main" },
      h("span", { class: "hit-title" }, hit.title),
      hit.detail ? h("span", { class: "hit-detail" }, hit.detail) : null),
    hit.kind !== "project" && hit.project_id !== null && hit.project_id !== state.projectId
      ? h("span", { class: "hit-project", title: `In the project ${hit.project_name}` }, hit.project_name) : null,
  )));
}

function markSearchActive() {
  for (const [index, el] of [...searchResults.children].entries()) {
    const isActive = index === state.searchIndex;
    el.classList.toggle("active", isActive);
    el.setAttribute("aria-selected", String(isActive));
    if (isActive) el.scrollIntoView({ block: "nearest" });
  }
}

// Go to what was found: a project shows; a task or list opens in its project; a label narrows the list to it (in
// the project showing when it has it); a sticky note is shown on its board.
async function goToHit(hit) {
  hideSearch();
  searchInput.value = "";
  searchInput.blur();
  closeOverlay("projects");
  closeOverlay("settings");
  if (hit.kind === "project") {
    await setProject(hit.id);
    return;
  }
  const projectId = hit.kind === "label" && hit.project_ids.includes(state.projectId) ? state.projectId : hit.project_id;
  await setProject(projectId, { isQuiet: hit.kind === "note" ? false : true });
  if (hit.kind === "task" || hit.kind === "list") {
    await setView("tasks");
    if (hit.status) state.collapsed.delete(hit.status);
    select(hit.id);
    return;
  }
  if (hit.kind === "label") {
    await setView("tasks");
    state.labelFilter = hit.title;
    renderList();
    return;
  }
  if (hit.task_id !== null) {
    await setView("tasks");
    await openTaskBoard(hit.task_id, "stickies");
    if (!noteById(hit.id)) await act(loadNotes());
    revealNote(hit.id);
    return;
  }
  await showNoteOnBoard(hit.id);
}

searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  const query = searchInput.value.trim();
  if (!query) { hideSearch(); return; }
  searchTimer = setTimeout(() => runSearch(query), 120);
});
searchInput.addEventListener("focus", () => { if (searchInput.value.trim()) runSearch(searchInput.value.trim()); });
searchInput.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    event.preventDefault();
    if (searchResults.hidden) { searchInput.value = ""; searchInput.blur(); } else hideSearch();
    return;
  }
  if (searchResults.hidden || !state.searchHits.length) return;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const step = event.key === "ArrowDown" ? 1 : -1;
    state.searchIndex = (state.searchIndex + step + state.searchHits.length) % state.searchHits.length;
    markSearchActive();
  } else if (event.key === "Enter") {
    event.preventDefault();
    const hit = state.searchHits[state.searchIndex];
    if (hit) goToHit(hit);
  }
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest?.("#search")) hideSearch();
}, true);

// -- labels -----------------------------------------------------------------

const LABEL_COLOURS = 7;

// The same label always gets the same colour.
function labelColour(label) {
  let hash = 0;
  for (const char of label.toLowerCase()) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
  return `lc-${hash % LABEL_COLOURS}`;
}

// Every label on the list with how many tasks carry it, the most used first.
function labelCounts() {
  const counts = new Map();
  for (const task of state.tasks) for (const label of task.labels || []) counts.set(label, (counts.get(label) || 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
}

function filterBy(label) {
  state.labelFilter = state.labelFilter === label ? null : label;
  renderList();
}

// A label on a task's row; clicking it narrows the list to that label.
function labelChip(label) {
  return h("button", {
    class: `label-chip ${labelColour(label)}`, title: `Show only ${label}`, "data-label": label,
    onclick: (event) => { event.stopPropagation(); filterBy(label); },
  }, label);
}

// Every label on the list above it, to narrow the list to one.
function renderLabelBar() {
  const counts = labelCounts();
  if (!counts.length) return null;
  return h("div", { class: "label-bar", id: "label-bar" },
    counts.map(([label, count]) => {
      const isActive = state.labelFilter === label;
      return h("button", {
        class: `label-chip ${labelColour(label)}` + (isActive ? " active" : ""), "data-label": label,
        title: isActive ? "Show every task" : `Show only ${label}`, "aria-pressed": String(isActive),
        onclick: () => filterBy(label),
      }, label, h("span", { class: "label-count" }, count));
    }),
    state.labelFilter ? h("button", { class: "label-clear", id: "clear-label-filter", onclick: () => filterBy(null) }, "Show all") : null,
  );
}

// The task's labels in the detail: remove one with its x, add one from the list's labels or a new one.
function renderLabels(task) {
  const row = h("div", { class: "d-labels", id: "detail-labels" });
  if (task.labels === null) {
    row.append(h("span", { class: "muted labels-pending" }, "Picking labels..."));
    return row;
  }
  for (const label of task.labels) {
    row.append(h("span", { class: `label-chip ${labelColour(label)}`, "data-label": label }, label,
      h("button", {
        class: "label-x", title: `Remove ${label}`, "aria-label": `Remove ${label}`,
        onclick: () => patch(task.id, { labels: task.labels.filter((other) => other !== label) }),
      }, "×")));
  }
  if (state.addingLabelTo === task.id) {
    const options = labelCounts().map(([label]) => label).filter((label) => !task.labels.includes(label));
    const input = h("input", { class: "label-input", id: "label-input", "data-part": OWN_PART, list: "known-labels", placeholder: "Label", maxlength: "30" });
    // The box gives up the focus first, so the detail redraws with the new label rather than waiting on it.
    const finish = (value) => {
      state.addingLabelTo = null;
      input.blur();
      const isNew = value && !task.labels.some((label) => label.toLowerCase() === value.toLowerCase());
      if (isNew) patch(task.id, { labels: [...task.labels, value] });
      else renderDetail();
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); finish(input.value.trim()); }
      if (event.key === "Escape") { event.preventDefault(); finish(""); }
    });
    input.addEventListener("blur", () => { if (state.addingLabelTo === task.id) finish(input.value.trim()); });
    row.append(input, h("datalist", { id: "known-labels" }, options.map((label) => h("option", { value: label }))));
    setTimeout(() => input.focus(), 0);
  } else {
    row.append(h("button", {
      class: "label-add", id: "add-label",
      onclick: () => { state.addingLabelTo = task.id; renderDetail(); },
    }, task.labels.length ? "+ Label" : "+ Add a label"));
  }
  return row;
}

// -- dates --------------------------------------------------------------------

// A task's day is kept as YYYY-MM-DD in the owner's time zone, and its time of day as HH:MM. The list says which zone
// that is, and the page reads days and times in it, whatever zone this screen is in (this screen's until it says).
function dayKey(moment) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: state.timeZone || undefined, year: "numeric", month: "2-digit", day: "2-digit" }).format(moment);
}

function todayKey(offsetDays = 0) {
  const [year, month, day] = dayKey(new Date()).split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + offsetDays)).toISOString().slice(0, 10);
}

// The time of day of a moment (a reminder's, say), in the owner's zone: "4:45 PM".
function momentClock(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", timeZone: state.timeZone || undefined });
}

function dateOfKey(key) {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(year, month - 1, day);
}

function clockText(hhmm) {
  const [hour, minute] = hhmm.split(":").map(Number);
  return new Date(2000, 0, 1, hour, minute).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

// A day as the list says it: Today, Tomorrow, Yesterday, a weekday within the coming week, else the date ("Nov 20",
// with the year when it is not this one). The long form always names the date ("Fri, Nov 20").
function dayText(key, { isLong = false } = {}) {
  if (key === todayKey()) return "Today";
  if (key === todayKey(1)) return "Tomorrow";
  if (key === todayKey(-1)) return "Yesterday";
  const date = dateOfKey(key);
  if (!isLong && key > todayKey() && key <= todayKey(6)) return date.toLocaleDateString([], { weekday: "short" });
  const isThisYear = date.getFullYear() === new Date().getFullYear();
  return date.toLocaleDateString([], { weekday: isLong ? "short" : undefined, month: "short", day: "numeric", year: isThisYear ? undefined : "numeric" });
}

// When a task is for: short for its row ("Fri 5:00 PM", "by tomorrow"), long for its details ("Fri, Nov 20 at 5:00 PM").
function dueText(task, { isLong = false } = {}) {
  if (!task.due_date) return "";
  const day = dayText(task.due_date, { isLong });
  const words = task.due_time ? `${day}${isLong ? " at" : ""} ${clockText(task.due_time)}` : day;
  if (task.due_kind !== "by") return words;
  return `by ${["Today", "Tomorrow", "Yesterday"].includes(day) ? words[0].toLowerCase() + words.slice(1) : words}`;
}

// Past its day, or past its time today, and not done.
function isOverdue(task) {
  if (!task.due_date || task.status === "done") return false;
  if (task.due_date < todayKey()) return true;
  return Boolean(task.due_at) && task.due_date === todayKey() && new Date(task.due_at) < new Date();
}

function remindsLater(task) {
  return Boolean(task.remind_at) && task.status !== "done" && new Date(task.remind_at) > new Date();
}

function dueChip(task) {
  if (!task.due_date || task.status === "done") return null;
  const reminder = remindsLater(task) ? ` · reminder at ${momentClock(task.remind_at)}` : "";
  return h("span", {
    class: "due-chip" + (isOverdue(task) ? " overdue" : task.due_date === todayKey() ? " today" : ""),
    title: dueText(task, { isLong: true }) + reminder,
  }, h("span", { class: "due-icon", html: reminder ? BELL_SVG : CLOCK_SVG }), dueText(task));
}

// The section a task shows under: Pinned, an open task with a day under Overdue, Today or Upcoming, else its status.
function sectionKeyOf(task) {
  if (task.pinned_at && task.list_id === null) return "pinned";
  if (task.status !== "open" || !task.due_date) return task.status;
  const today = todayKey();
  return task.due_date < today ? "overdue" : task.due_date === today ? "today" : "upcoming";
}

// -- list -------------------------------------------------------------------

function matchesFilter(task) {
  return state.labelFilter === null || (task.labels || []).includes(state.labelFilter);
}

// What the owner pinned, at the top of the list in the order they pinned it, whatever its status.
function pinnedTasks() {
  return state.tasks
    .filter((task) => task.pinned_at && task.list_id === null && matchesFilter(task))
    .sort((a, b) => a.pinned_at.localeCompare(b.pinned_at));
}

function sortedFor(status) {
  // An item on a list shows under its list, not on its own; a pinned task, under Pinned.
  const items = state.tasks.filter((task) => task.status === status && task.list_id === null && !task.pinned_at && matchesFilter(task));
  if (status === "done") return items.sort((a, b) => (b.done_at || "").localeCompare(a.done_at || ""));
  if (status === "waiting") return items.sort((a, b) => a.updated_at.localeCompare(b.updated_at));
  return items;
}

function renderList() {
  const list = document.getElementById("list");
  const scroll = list.scrollTop;
  list.replaceChildren();
  const bar = renderLabelBar();
  if (bar) list.append(bar);
  const sectionHead = (key, label, count) => {
    const isCollapsed = state.collapsed.has(key);
    return h("button", {
      class: "section-head" + (isCollapsed ? " collapsed" : ""),
      "data-section": key,
      onclick: () => {
        if (isCollapsed) state.collapsed.delete(key);
        else state.collapsed.add(key);
        renderList();
        // Done unfolded: its items' details are fetched ahead too.
        if (isCollapsed) fetchDetailsAhead();
      },
    }, label, h("span", { class: "count" }, `(${count})`), h("span", { class: "chev" }));
  };
  const pinned = pinnedTasks();
  if (pinned.length) {
    list.append(sectionHead("pinned", "Pinned", pinned.length));
    if (!state.collapsed.has("pinned")) for (const task of pinned) list.append(renderRow(task));
  }
  for (const section of listSections()) {
    list.append(sectionHead(section.key, section.label, section.items.length));
    if (state.collapsed.has(section.key)) continue;
    if (section.items.length === 0) list.append(h("div", { class: "empty-section" }, section.empty));
    for (const task of section.items) list.append(renderRow(task));
  }
  list.scrollTop = scroll;
}

// The sections the list shows, in order, with what is under each. Open tasks with a day go under Overdue, Today and
// Upcoming (each shown only with something in it), soonest first; Open keeps the rest, and shows empty only when no
// day section does. Narrowed to a label, the list leaves out the sections with nothing under it; so does a project
// agents are kept out of, for the agents' sections.
function listSections() {
  const today = todayKey();
  const soonest = (a, b) => (a.due_date + (a.due_time || "")).localeCompare(b.due_date + (b.due_time || "")) || a.id - b.id;
  state.listKeepsAgentsOut = projectKeepsAgentsOut();
  const sections = [];
  for (const section of SECTIONS) {
    let items = sortedFor(section.status);
    if (section.status === "open") {
      const dated = items.filter((task) => task.due_date).sort(soonest);
      const days = [
        { key: "overdue", label: "Overdue", items: dated.filter((task) => task.due_date < today) },
        { key: "today", label: "Today", items: dated.filter((task) => task.due_date === today) },
        { key: "upcoming", label: "Upcoming", items: dated.filter((task) => task.due_date > today) },
      ].filter((day) => day.items.length);
      sections.push(...days);
      items = items.filter((task) => !task.due_date);
      if (items.length === 0 && days.length) continue;
    }
    if (items.length === 0 && (state.labelFilter || (section.isAgents && state.listKeepsAgentsOut))) continue;
    sections.push({ key: section.status, label: section.label, items, empty: section.empty });
  }
  return sections;
}

// A project that keeps agents out, or off both its tasks and its lists, has nothing for agents to wait or work on.
function projectKeepsAgentsOut() {
  const project = currentProject();
  return Boolean(project) && (!project.agents_may_connect || (!project.agents_on_tasks && !project.agents_on_lists));
}

// The row of the task or list that holds what is open in the detail (an item open shows its list's row as selected).
function selectedRowId() {
  const open = state.tasks.find((task) => task.id === state.selectedId);
  return open && open.list_id !== null ? open.list_id : state.selectedId;
}

function renderListRow(task) {
  const meta = [
    waitingChip(task),
    h("span", { class: "progress" }, `${task.items_done} of ${task.items_total}`),
    h("span", { class: "bar" }, h("i", { style: `width:${task.items_total ? Math.round((100 * task.items_done) / task.items_total) : 0}%` })),
    ...(task.labels || []).map((label) => labelChip(label)),
    dueChip(task),
  ].filter(Boolean);
  if (task.for_agents && task.status !== "done") meta.push(h("span", { class: "for-agents" }, "For agents"));
  if (fromEtchMark(task)) meta.push(fromEtchMark(task));
  const waiting = state.tasks.find((item) => item.list_id === task.id && item.status === "waiting");
  return h("div", {
    class: `task list-row ${task.status}` + (task.id === selectedRowId() ? " selected" : "") + linkedClass(task.id),
    style: linkedStyle(task.id),
    id: `task-${task.id}`,
    "data-task-id": task.id,
    onclick: () => select(task.id),
    oncontextmenu: (event) => openTaskMenu(event, task),
  },
    h("span", { class: "list-icon", html: LIST_SVG, title: "A list" }),
    h("div", { class: "task-body" },
      h("div", { class: "task-line" }, symbolEl(task, "row"), codeEl(task, "row"), h("div", { class: "task-title" }, task.title)),
      waiting ? h("div", { class: "task-question" }, `${waiting.agent_name} asks about “${waiting.title}”: ${waiting.open_question}`) : null,
      h("div", { class: "task-meta" }, meta),
    ),
    h("span", { class: `pill ${task.status}` }, PILL_TEXT[task.status]),
  );
}

function renderRow(task) {
  if (task.kind === "list") return renderListRow(task);
  const meta = [waitingChip(task), ...(task.labels || []).map((label) => labelChip(label))].filter(Boolean);
  const due = dueChip(task);
  if (due) meta.push(due);
  if (task.source === "voice") meta.push(h("span", { html: MIC_SVG }), h("span", {}, `From voice · ${formatTime(task.created_at)}`));
  else if (task.source === "agent") meta.push(h("span", {}, `Added by ${task.added_by}`));
  else meta.push(h("span", {}, `Typed · ${formatTime(task.created_at)}`));
  if (task.agent_name) meta.push(h("span", {}, "·"), h("span", {}, task.agent_name));
  if (task.for_agents && task.status === "open") meta.push(h("span", {}, "·"), h("span", { class: "for-agents" }, "For agents"));
  if (task.mentions_you) meta.push(h("span", { class: "tag-chip", title: "An agent tagged you on this" }, "@ You"));
  if (fromEtchMark(task)) meta.push(fromEtchMark(task));
  return h("div", {
    class: `task ${task.status}` + (task.id === selectedRowId() ? " selected" : "") + linkedClass(task.id),
    style: linkedStyle(task.id),
    id: `task-${task.id}`,
    "data-task-id": task.id,
    onclick: () => select(task.id),
    oncontextmenu: (event) => openTaskMenu(event, task),
  },
    h("button", {
      class: "check",
      title: task.status === "done" ? "Mark not done" : "Mark done",
      "aria-label": task.status === "done" ? "Mark not done" : "Mark done",
      onclick: (event) => {
        event.stopPropagation();
        setStatus(task.id, task.status === "done" ? "open" : "done");
      },
    }),
    h("div", { class: "task-body" },
      h("div", { class: "task-line" }, symbolEl(task, "row"), codeEl(task, "row"), h("div", { class: "task-title" }, task.title)),
      task.open_question ? h("div", { class: "task-question" }, `${task.agent_name} asks: ${task.open_question}`) : null,
      h("div", { class: "task-meta" }, meta),
    ),
    h("span", { class: `pill ${task.status}` }, PILL_TEXT[task.status]),
  );
}

// -- detail -----------------------------------------------------------------

// A textarea with Save and Cancel, for editing in place. The buttons keep the focus in the textarea, so the
// live refresh (held off while something in the detail has focus) cannot redraw them away mid-click.
function inlineEditor({ id, text, hint, saveLabel, onSave }) {
  const box = h("textarea", { class: "inline-edit", id, "data-part": OWN_PART });
  box.value = text;
  box.addEventListener("input", () => { if (state.editing) state.editing.text = box.value; });
  const keepFocus = (event) => event.preventDefault();
  const save = h("button", { class: "btn primary", id: `${id}-save`, onmousedown: keepFocus }, saveLabel);
  save.addEventListener("click", async () => {
    const value = box.value.trim();
    if (!value) return;
    save.disabled = true;
    save.textContent = "Saving...";
    const done = await onSave(value);
    if (!done) {
      save.disabled = false;
      save.textContent = saveLabel;
    }
  });
  const cancel = h("button", {
    class: "btn", id: `${id}-cancel`, onmousedown: keepFocus,
    onclick: () => { state.editing = null; renderDetail(); },
  }, "Cancel");
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) save.click();
    if (event.key === "Escape") cancel.click();
  });
  setTimeout(() => { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }, 0);
  return h("div", { class: "editor" }, box,
    h("div", { class: "reply-row" }, h("span", { class: "reply-hint" }, hint), h("span", { class: "spacer" }), cancel, save));
}

function renderSaid(task) {
  const note = task.voice_note;
  const text = note.text;
  const heard = task.said || text;
  const editing = state.editing?.kind === "said" && state.editing.taskId === task.id;
  let body;
  if (editing) {
    body = inlineEditor({
      id: "said-edit",
      text: state.editing.text,
      hint: "Fix what was misheard. The title and notes are redone from it, and the agent is told.",
      saveLabel: "Update task",
      onSave: async (value) => {
        const updated = await act(api("POST", `/api/tasks/${task.id}/said`, { text: value }));
        if (!updated) return false;
        state.editing = null;
        showDetail(updated);
        renderDetail();
        refresh();
        return true;
      },
    });
  } else if (task.said_corrected) {
    body = [
      h("div", { class: "said", id: "said-corrected" }, `“${task.said_corrected}”`),
      h("div", { class: "heard-as" }, `Heard as: “${heard}”`),
    ];
  } else {
    const at = task.said ? text.indexOf(task.said) : -1;
    body = at < 0
      ? h("div", { class: "said" }, `“${text}”`)
      : h("div", { class: "said" }, "“" + text.slice(0, at), h("mark", {}, task.said), text.slice(at + task.said.length) + "”");
  }
  return h("div", { class: "block" },
    h("div", { class: "label" }, "What you said"),
    body,
    h("div", { class: "said-src" },
      h("span", {}, `Heard${note.device ? ` on ${note.device}` : ""} · ${formatTime(note.heard_at)}`),
      editing ? null : h("a", {
        href: "#", id: "edit-said",
        onclick: (event) => {
          event.preventDefault();
          state.editing = { kind: "said", taskId: task.id, text: task.said_corrected || heard };
          renderDetail();
        },
      }, "Edit"),
      h("a", { href: "#", id: "open-voice-note", onclick: (event) => { event.preventDefault(); openVoiceNote(note.id); } }, "Full voice note"),
    ),
  );
}

function eventHeadline(event) {
  const name = event.actor_name;
  switch (event.kind) {
    case "claimed": return [h("b", {}, name), " picked this up"];
    case "update": return [h("b", {}, name), " posted an update"];
    case "comment": return [h("b", {}, name), " commented"];
    case "question": return [h("b", {}, name), " asked"];
    case "reply": return [h("b", {}, "You"), " replied"];
    case "edited": return [h("b", {}, "You"), " edited a reply"];
    case "corrected": return [h("b", {}, "You"), " corrected what you said"];
    case "result": return [h("b", {}, name), " finished"];
    case "released": return event.actor === "you" ? [h("b", {}, "You"), " took this back"] : [h("b", {}, name), " gave this back"];
    case "expired": return [h("b", {}, "Back to open")];
    case "done": return [h("b", {}, "You"), " marked this done"];
    case "reopened": return [h("b", {}, "You"), " reopened this"];
    case "reminder": return [h("b", {}, "mlem"), " reminded you"];
    case "moved": return [h("b", {}, "You"), " moved this"];
    default: return [h("b", {}, name)];
  }
}

// A list's own activity (done, reopened, an agent finishing its last item): read only.
function renderEvents(list) {
  return h("div", { class: "block" }, h("div", { class: "label" }, "Activity"),
    h("ul", { class: "thread" }, list.events.map((event) => {
      const who = event.actor === "you" ? "you" : event.actor === "agent" ? "agent" : "sys";
      const initials = who === "you" ? "You" : who === "sys" ? "" : event.actor_name.split(/\s+/).map((word) => word[0]).join("").slice(0, 2).toUpperCase();
      return h("li", { class: `ev ${event.kind}`, "data-event-id": event.id },
        h("div", { class: `ev-avatar ${who}` }, initials),
        h("div", { class: "ev-body" },
          h("div", { class: "ev-head" }, eventHeadline(event), ` · ${formatTime(event.at)}`),
          event.text ? h("div", { class: "ev-text" }, event.text) : null,
        ));
    })));
}

function renderThread(task) {
  const block = h("div", { class: "block" }, h("div", { class: "label" }, "Activity"));
  if (task.events.length === 0) {
    block.append(h("div", { class: "switch-hint" },
      task.for_agents ? "No agent has picked this up yet." : "Agents leave this alone until you turn on “Agents can work on this”."));
  } else {
    const list = h("ul", { class: "thread" });
    for (const event of task.events) {
      const who = event.actor === "you" ? "you" : event.actor === "agent" ? "agent" : "sys";
      const initials = who === "you" ? "You" : who === "sys" ? "" : event.actor_name.split(/\s+/).map((word) => word[0]).join("").slice(0, 2).toUpperCase();
      const isEditable = event.actor === "you" && event.kind === "reply";
      const isEditing = isEditable && state.editing?.kind === "event" && state.editing.eventId === event.id;
      let text = null;
      if (isEditing) {
        text = inlineEditor({
          id: "event-edit",
          text: state.editing.text,
          hint: task.agent_name ? `${task.agent_name} is told you changed it.` : "",
          saveLabel: "Save",
          onSave: async (value) => {
            const updated = await act(api("PATCH", `/api/tasks/${task.id}/events/${event.id}`, { text: value }));
            if (!updated) return false;
            state.editing = null;
            showDetail(updated);
            renderDetail();
            refresh();
            return true;
          },
        });
      } else if (event.text && event.kind !== "edited") {
        // An edit's new wording already shows on the reply it changed.
        text = h("div", { class: "ev-text" }, event.text);
      }
      list.append(h("li", { class: `ev ${event.kind}` + (event.mentions_you ? " mentions" : ""), "data-event-id": event.id },
        h("div", { class: `ev-avatar ${who}` }, initials),
        h("div", { class: "ev-body" },
          h("div", { class: "ev-head" }, eventHeadline(event), ` · ${formatTime(event.at)}`,
            event.mentions_you ? h("span", { class: "tag-chip" }, "@ You") : null,
            isEditable && !isEditing ? h("button", {
              class: "ev-edit", title: "Edit this reply",
              onclick: () => { state.editing = { kind: "event", taskId: task.id, eventId: event.id, text: event.text }; renderDetail(); },
            }, "Edit") : null,
          ),
          text,
          event.previous_texts.length && !isEditing ? h("details", { class: "earlier" },
            h("summary", {}, `Edited · ${formatTime(event.edited_at)}`),
            event.previous_texts.map((before) => h("div", { class: "earlier-text" }, `Before: ${before}`)),
          ) : null,
        ),
      ));
    }
    block.append(list);
  }
  block.append(renderReplyBox(task));
  return block;
}

function renderReplyBox(task) {
  const isWaiting = task.status === "waiting";
  const box = h("textarea", {
    id: "reply-text", "data-part": OWN_PART,
    placeholder: isWaiting ? `Answer ${task.agent_name}...` : "Add a note to this task's thread...",
  });
  box.value = state.drafts.get(task.id) || "";
  box.addEventListener("input", () => state.drafts.set(task.id, box.value));
  const send = async () => {
    const text = box.value.trim();
    if (!text) return;
    const updated = await act(api("POST", `/api/tasks/${task.id}/replies`, { text }));
    if (updated) {
      state.drafts.delete(task.id);
      box.value = "";
      showDetail(updated);
      refresh();
    }
  };
  box.addEventListener("keydown", (event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) send(); });
  return h("div", { class: "reply" + (isWaiting ? " waiting" : "") }, box,
    h("div", { class: "reply-row" },
      h("span", { class: "reply-hint" }, isWaiting ? `${task.agent_name} picks up your answer and carries on.` : ""),
      h("span", { class: "spacer" }),
      h("button", { class: "btn primary", id: "send-reply", onclick: send }, isWaiting ? "Send answer" : "Add note"),
    ),
  );
}

function editableTitle(task) {
  const title = h("h2", { class: "d-title", contenteditable: "true", spellcheck: "false", id: "detail-title" }, task.title);
  const saveTitle = () => {
    const value = title.textContent.trim();
    if (value && value !== task.title) patch(task.id, { title: value });
    else title.textContent = task.title;
  };
  title.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); title.blur(); } });
  title.addEventListener("blur", saveTitle);
  return title;
}

// The task's name, with pinning it, marking it done and deleting it beside it.
function detailHead(task, actions) {
  return h("div", { class: "d-head" }, symbolButton(task), codeEl(task, "head"), editableTitle(task),
    h("div", { class: "d-head-actions" }, pinButton(task), linkButton(task), taskSettingsButton(task, "detail-settings"), actions));
}

function taskSettingsButton(task, id) {
  const what = task.kind === "list" ? "list" : "task";
  return h("button", {
    type: "button", class: "icon-btn", id, html: GEAR_SVG, "aria-label": `This ${what}'s settings`, title: `This ${what}'s settings`,
    onclick: () => openSettings(null, task.id),
  });
}

// An item shows under its list, so only a task or a list on its own is pinned.
function pinButton(task) {
  if (task.list_id !== null) return null;
  const isPinned = Boolean(task.pinned_at);
  return h("button", {
    type: "button", class: "icon-btn pin", id: "detail-pin", html: PIN_SVG, "aria-pressed": String(isPinned),
    "aria-label": isPinned ? "Unpin" : "Pin to the top", title: isPinned ? "Unpin from the top of the list" : "Pin to the top of the list",
    onclick: () => patch(task.id, { pinned: !isPinned }),
  });
}

// -- a task's own board, and the menu on a task -----------------------------------------------------------------------

function whiteboardOffered() {
  return boards.setup?.kind !== "notes";
}

function hasWhiteboard(task) {
  return task.board === "whiteboard" || task.board === "both";
}

function hasStickies(task) {
  return task.board === "stickies" || task.board === "both";
}

// Open the task's board and its sticky notes, and add whichever it does not have yet.
function boardControls(task) {
  const buttons = [];
  const offersBoard = whiteboardOffered();
  if (hasWhiteboard(task) && offersBoard) {
    buttons.push(h("button", { class: "btn", id: "detail-open-whiteboard", onclick: () => openTaskBoard(task.id, "whiteboard") }, "Open board"));
  }
  if (hasStickies(task) || (task.board === "whiteboard" && !offersBoard)) {
    buttons.push(h("button", { class: "btn", id: "detail-open-stickies", onclick: () => openTaskBoard(task.id, "stickies") }, "Open stickies"));
  }
  if (!hasStickies(task)) {
    buttons.push(h("button", { class: "btn", id: "detail-add-stickies", title: "Sticky notes of its own", onclick: () => addBoard(task, "stickies") }, "+ Stickies"));
  }
  if (!hasWhiteboard(task) && offersBoard) {
    buttons.push(h("button", { class: "btn", id: "detail-add-whiteboard", title: "A whiteboard of its own", onclick: () => addBoard(task, "whiteboard") }, "+ Board"));
  }
  return h("div", { class: "d-board", id: "detail-board" }, buttons);
}

// Give a task its sticky notes or its whiteboard, beside the other if it has it, and open what was added.
async function addBoard(task, part) {
  const other = part === "stickies" ? hasWhiteboard(task) : hasStickies(task);
  const updated = await act(api("PATCH", `/api/tasks/${task.id}`, { board: other ? "both" : part }));
  if (!updated) return;
  await refresh();
  await openTaskBoard(task.id, part);
}

function taskMenuItems(task) {
  const items = [];
  if (hasWhiteboard(task) && whiteboardOffered()) items.push({ label: "Open its board", run: () => openTaskBoard(task.id, "whiteboard") });
  if (hasStickies(task)) items.push({ label: "Open its stickies", run: () => openTaskBoard(task.id, "stickies") });
  if (!hasStickies(task)) items.push({ label: "Add stickies", run: () => addBoard(task, "stickies") });
  if (!hasWhiteboard(task) && whiteboardOffered()) items.push({ label: "Add a board", run: () => addBoard(task, "whiteboard") });
  items.push({ label: "Settings", run: () => openSettings(null, task.id) });
  items.push({ label: "Copy link", run: () => copyLink(taskLink(task), `“${task.title}”`) });
  if (task.list_id === null && state.projects.length > 1) {
    const at = { x: menuPoint.x, y: menuPoint.y };
    items.push({ label: "Move to another project…", run: () => showMenu(at, moveMenuItems(task)) });
  }
  items.push("-");
  if (task.list_id === null) items.push({ label: task.pinned_at ? "Unpin" : "Pin to the top", run: () => patch(task.id, { pinned: !task.pinned_at }) });
  items.push({ label: task.status === "done" ? "Mark not done" : task.kind === "list" ? "Mark all done" : "Mark done",
    run: () => setStatus(task.id, task.status === "done" ? "open" : "done") });
  items.push({ label: "Delete", danger: true, run: () => deleteTask(task, deleteQuestion(task)) });
  return items;
}

// A right-click on a task opens what can be done to it. It is marked handled, so the workspace's own menu stands aside.
// Where the last task menu opened, so a menu it leads to opens there too.
const menuPoint = { x: 0, y: 0 };

function openTaskMenu(event, task) {
  event.preventDefault();
  Object.assign(menuPoint, { x: event.clientX, y: event.clientY });
  showMenu({ x: event.clientX, y: event.clientY }, taskMenuItems(task));
}

// -- moving a task (or a list, with its items) to another project

function moveMenuItems(task) {
  return state.projects.map((project) => ({
    icon: projectGlyph(project, "small"),
    label: project.id === task.project_id ? `${project.name} (where it is)` : project.name,
    isOn: project.id === task.project_id,
    run: () => { if (project.id !== task.project_id) moveToProject(task, project); },
  }));
}

async function moveToProject(task, project) {
  const moved = await act(api("PATCH", `/api/tasks/${task.id}`, { project_id: project.id }));
  if (!moved) return;
  const what = task.kind === "list" ? "list" : "task";
  showToast(`Moved the ${what} “${task.title}” to ${project.name}`, async () => {
    await setProject(project.id);
    select(task.id);
  }, "Go there");
  if (state.selectedId === task.id && task.project_id === state.projectId) {
    state.selectedId = null;
    state.detail = null;
    state.detailKey = "";
  }
  await refresh();
  if (state.detail === null) loadDetail();
  loadProjects();
}

// In a task's details: the project it is in, which opens the projects to move it to (an item goes with its list).
function projectButton(task) {
  const project = projectById(task.project_id);
  if (!project || task.list_id !== null || state.projects.length < 2) return null;
  return h("button", {
    type: "button", class: "btn swap detail-project", id: "detail-project", title: "Move it to another project",
    onclick: (event) => showMenu(event.currentTarget, moveMenuItems(task)),
  }, projectGlyph(project, "small"), project.name, h("span", { class: "chev-d" }));
}

// A small menu at a point, or under an element: items run on a click, "-" draws a line between them.
function showMenu(at, items) {
  closeMenu();
  const menu = h("div", { class: "menu", id: "menu", role: "menu" }, items.filter(Boolean).map((item) => item === "-"
    ? h("div", { class: "menu-line", role: "separator" })
    : h("button", { type: "button", role: "menuitem", class: "menu-item" + (item.danger ? " danger" : "") + (item.isOn ? " on" : ""),
        "aria-checked": item.isOn === undefined ? null : String(item.isOn),
        onclick: () => { closeMenu(); item.run(); } }, item.icon || null, item.label)));
  document.body.append(menu);
  placeMenu(menu, at);
  menu.querySelector("button")?.focus();
}

// Puts a menu at a point, or under an element, kept inside the window.
function placeMenu(menu, at) {
  const anchor = at instanceof Element ? at.getBoundingClientRect() : null;
  const spot = anchor ? { x: anchor.left, y: anchor.bottom + 4 } : at;
  const size = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(spot.x, innerWidth - size.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(spot.y, innerHeight - size.height - 8))}px`;
}

function closeMenu() {
  document.getElementById("menu")?.remove();
}

document.addEventListener("pointerdown", (event) => { if (!event.target.closest?.("#menu")) closeMenu(); }, true);
window.addEventListener("blur", closeMenu);
// The project picker stays open when the window changes size, as it does when a phone's keyboard comes up for its box;
// it is moved to stay under the add box. Other menus close.
window.addEventListener("resize", () => {
  const menu = document.getElementById("menu");
  if (menu?.classList.contains("project-picker")) placeMenu(menu, document.getElementById("add-project"));
  else closeMenu();
});
document.getElementById("list").addEventListener("scroll", closeMenu);

function backBar() {
  // On a phone the way back to the list stays pinned at the top while the task scrolls under it.
  return h("div", { class: "back-bar" },
    h("button", { class: "btn back", onclick: () => document.body.classList.remove("show-detail") }, "← All tasks"));
}

// What deleting takes with it, its own board and sticky notes included: those cannot be had back.
function deleteQuestion(task) {
  const asked = task.kind === "list"
    ? `Delete "${task.title}" and its ${task.items_total} item${task.items_total === 1 ? "" : "s"}?`
    : `Delete "${task.title}"? Its thread goes with it.`;
  const board = { whiteboard: "its board", stickies: "its stickies", both: "its board and its stickies" }[task.board];
  return board ? `${asked}\n\nIt has ${board}: everything on ${task.board === "both" ? "them" : "it"} is deleted too. This cannot be undone.` : asked;
}

async function deleteTask(task, question) {
  if (!confirm(question)) return;
  if (await act(api("DELETE", `/api/tasks/${task.id}`))) {
    if (state.selectedId === task.id) {
      state.selectedId = task.list_id;
      state.detail = null;
      if (task.list_id === null) document.body.classList.remove("show-detail");
    }
    refresh();
  }
}

function deleteButton(task, question) {
  return h("button", { class: "btn danger", id: "detail-delete", onclick: () => deleteTask(task, question) }, "Delete");
}

async function addItems(list, text) {
  const items = text.split("\n").map((line) => line.trim()).filter(Boolean);
  if (!items.length) return;
  const updated = await act(api("POST", `/api/tasks/${list.id}/items`, { items }));
  if (updated) {
    // The box still has the focus, which would hold the redraw off: draw the list now, and give the box the focus
    // back for the next item.
    state.focusItemBoxOf = list.id;
    state.detail = updated;
    state.detailKey = JSON.stringify(updated);
    renderDetail();
    refresh();
  }
}

function renderItem(list, item) {
  const isDone = item.status === "done";
  return h("li", { class: `item ${item.status}`, id: `item-${item.id}`, "data-task-id": item.id, onclick: () => select(item.id) },
    h("button", {
      class: "box", title: isDone ? "Mark not done" : "Mark done", "aria-label": isDone ? `Mark ${item.title} not done` : `Mark ${item.title} done`,
      onclick: (event) => { event.stopPropagation(); setStatus(item.id, isDone ? "open" : "done"); },
    }),
    h("span", { class: "item-main" },
      h("span", { class: "item-line" }, symbolEl(item, "row"), codeEl(item, "row"), h("span", { class: "item-text" }, item.title), fromEtchMark(item)),
      itemDepsLine(item),
      item.open_question ? h("span", { class: "item-q" }, `${item.agent_name} asks: ${item.open_question}`) : null,
    ),
    // A list kept for the owner is a checklist; one agents work through shows where each item is.
    list.for_agents || item.status === "working" || item.status === "waiting"
      ? h("span", { class: `pill ${item.status}` }, PILL_TEXT[item.status])
      : null,
    h("button", { type: "button", class: "item-link", title: "Copy this item's link: it opens it in mlem", "aria-label": `Copy the link to ${item.title}`, html: LINK_SVG,
      onclick: (event) => { event.stopPropagation(); copyLink(linkTo("task", item.id, item.link), `“${item.title}”`); } }),
    h("span", { class: "chev-r", title: "Open as a task" }),
  );
}

// Under an item on its list: what blocks it and what it blocks, by code and name.
function itemDepsLine(item) {
  const named = (refs) => refs.map((ref) => `${codeOf(ref)} ${ref.title}`).join(", ");
  const before = item.blocked_by || [];
  const after = item.blocking || [];
  if (!before.length && !after.length) return null;
  return h("span", { class: "item-deps" },
    before.length ? h("span", {}, waitingChip(item), h("b", {}, "Blocked by "), named(before)) : null,
    after.length ? h("span", {}, h("b", {}, "Blocking "), named(after)) : null);
}

// On a row: how many things it still waits on, when it does.
function waitingChip(task) {
  if (task.status === "done") return null;
  const count = openBlockers(task).length;
  return count ? h("span", { class: "waiting-chip small", title: openBlockers(task).map((other) => other.title).join(", ") }, `Waiting on ${count}`) : null;
}

// -- where a task came from outside mlem (a message in etch), and what on its project's whiteboard it was made from

function isFromEtch(task) {
  return Boolean(task.origin && task.origin.app === "etch");
}

// The small mark on a row (or a list's item) made in etch.
function fromEtchMark(task) {
  return isFromEtch(task) ? h("span", { class: "from-etch", title: task.origin.label }, "from etch") : null;
}

// In a task's details: "Came from" with its link back and the words it was made from, "On the canvas" with the frame
// it was made from (opening the project's whiteboard on those shapes), and Open in etch.
function renderOrigin(task) {
  const origin = task.origin;
  const canvas = task.canvas_ref;
  if (!origin && !canvas) return null;
  const rows = [];
  if (origin) {
    rows.push(h("div", { class: "origin-row", id: "detail-origin" },
      h("span", { class: "origin-key" }, "Came from"),
      h("a", { class: "origin-link", id: "detail-origin-link", href: origin.link, target: "_blank", rel: "noopener", title: "Open where it came from" }, `${origin.label} ↗`)));
    if (origin.quote) rows.push(h("blockquote", { class: "origin-quote", id: "detail-origin-quote" }, `“${origin.quote}”`));
  }
  if (canvas) {
    rows.push(h("div", { class: "origin-row", id: "detail-canvas" },
      h("span", { class: "origin-key" }, "On the canvas"),
      h("button", { type: "button", class: "origin-link link-button", id: "detail-canvas-link", title: "Show it on the project's whiteboard",
        onclick: () => showOnCanvas(task) }, canvas.frame_name || "What it was made from")));
  }
  if (isFromEtch(task)) {
    rows.push(h("div", { class: "origin-actions" },
      h("a", { class: "btn", id: "detail-open-in-etch", href: origin.link, target: "_blank", rel: "noopener" }, "Open in etch")));
  }
  return h("div", { class: "block origins", id: "detail-origins" }, rows);
}

// The whiteboard the task was made on (its project's, or a task's own board when canvas_ref names one), brought to
// the shapes it was made from.
async function showOnCanvas(task) {
  const canvas = task.canvas_ref || {};
  const shapeIds = canvas.shape_ids?.length ? canvas.shape_ids : canvas.frame_id ? [canvas.frame_id] : [];
  if (canvas.board_task_id === null || canvas.board_task_id === undefined) {
    await showShapesOnWhiteboard(task.project_id, shapeIds);
    return;
  }
  if (task.project_id !== state.projectId) await setProject(task.project_id, { isQuiet: true });
  if (!taskById(canvas.board_task_id)) await refresh();
  await openTaskBoard(canvas.board_task_id, "whiteboard");
  if (!shapeIds.length || !wantsWhiteboard()) return;
  await mountTldraw(boards.setup);
  board.tldraw?.focusShapes(shapeIds);
  board.tldraw?.selectShapes(shapeIds);
}

function renderListDetail(list) {
  const detail = document.getElementById("detail");
  const metaBits = [
    h("span", { class: `pill ${list.status}` }, PILL_TEXT[list.status]),
    h("span", {}, `A list · ${list.items_done} of ${list.items_total} done`),
  ];
  if (list.source === "agent") {
    const origin = list.made_for_task_id !== null ? state.tasks.find((task) => task.id === list.made_for_task_id) : undefined;
    metaBits.push(origin
      ? h("span", {}, `Made by ${list.added_by} for `, h("button", { class: "made-for", id: "made-for", onclick: () => select(origin.id) }, `“${origin.title}”`))
      : h("span", {}, `Made by ${list.added_by}`));
  } else if (list.source === "voice") {
    metaBits.push(h("span", {}, "From a voice note"));
  }
  metaBits.push(projectButton(list));
  metaBits.push(boardControls(list));
  metaBits.push(h("button", { class: "btn swap", id: "detail-to-task", title: "Its items stay on as tasks of their own",
    onclick: () => patch(list.id, { kind: "task" }) }, "Turn into a task"));

  const instructions = h("textarea", {
    class: "notes instructions", id: "detail-notes",
    placeholder: "How should an agent work through this list? For example: in order, one agent for the whole list, ask me before paying for anything.",
  });
  instructions.value = list.notes;
  instructions.addEventListener("blur", () => { if (instructions.value !== list.notes) patch(list.id, { notes: instructions.value }); });

  const newItem = h("input", { id: "add-item", "data-part": OWN_PART, placeholder: "Add an item", maxlength: "500", autocomplete: "off" });
  newItem.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    const text = newItem.value;
    newItem.value = "";
    addItems(list, text);
  });
  newItem.addEventListener("paste", (event) => {
    // A pasted column of lines becomes one item per line.
    const text = event.clipboardData?.getData("text") || "";
    if (!text.includes("\n")) return;
    event.preventDefault();
    addItems(list, text);
  });

  const toggle = h("button", {
    class: "switch" + (list.for_agents ? " on" : ""), role: "switch", id: "detail-for-agents",
    "aria-checked": String(list.for_agents), "aria-label": "Agents can work on this list",
    onclick: () => patch(list.id, { for_agents: !list.for_agents }),
  });
  const hint = projectGateHint(list) || (list.for_agents ? "Applies to every item on it." : "Off: agents leave it alone. Turn on to have an agent work through it.");

  const actions = [
    h("button", { class: "btn", id: "detail-done", title: list.status === "done" ? "Reopen the list" : "Mark the whole list done",
      onclick: () => setStatus(list.id, list.status === "done" ? "open" : "done") },
      list.status === "done" ? "Mark not done" : "Mark all done"),
    deleteButton(list, deleteQuestion(list)),
  ];

  detail.append(...[
    backBar(),
    detailHead(list, actions),
    list.title_as_given ? h("details", { class: "earlier as-typed", id: "detail-as-typed" },
      h("summary", {}, "As typed"), h("div", { class: "earlier-text" }, list.title_as_given)) : null,
    h("div", { class: "d-meta" }, metaBits),
    renderOrigin(list),
    renderLabels(list),
    renderWhen(list),
    renderDependencies(list),
    hasAgentNotes(list) ? h("div", { class: "block" }, h("div", { class: "label" }, "Instructions for agents"), instructions) : null,
    h("div", { class: "block" },
      h("div", { class: "label" }, list.for_agents ? "Items · each opens as its own task" : "Items"),
      h("ul", { class: "items", id: "list-items" },
        list.items.map((item) => renderItem(list, item)),
        h("li", { class: "item-add" }, h("span", { class: "box" }), newItem)),
    ),
    h("div", { class: "block" },
      h("div", { class: "switch-row" }, toggle, h("span", {}, "Agents can work on this list"), h("span", { class: "switch-hint" }, hint)),
      list.agents_reason ? h("div", { class: "why", id: "agents-reason" }, list.agents_reason) : null,
    ),
    list.events.length ? renderEvents(list) : null,
  ].filter(Boolean));
  if (state.focusItemBoxOf === list.id) {
    state.focusItemBoxOf = null;
    setTimeout(() => newItem.focus(), 0);
  }
}

function renderDetail() {
  const detail = document.getElementById("detail");
  const task = state.detail;
  detail.replaceChildren();
  state.detailStale = false;
  state.detailProjectKey = task ? detailProjectKey(task) : "";
  if (!task) {
    detail.append(h("div", { class: "detail-empty" }, state.tasks.length ? "Pick a task to see its details." : "Your list is empty. Add a task above."));
    return;
  }
  if (task.kind === "list") {
    renderListDetail(task);
    return;
  }
  const isHeld = task.status === "working" || task.status === "waiting";
  const metaBits = [h("span", { class: `pill ${task.status}` }, PILL_TEXT[task.status])];
  if (task.agent_name && task.status !== "open") metaBits.push(h("span", {}, task.status === "done" ? `Last with ${task.agent_name}` : `With ${task.agent_name}`));
  if (task.on_list) metaBits.push(h("span", {}, `Item ${task.on_list.position} of ${task.on_list.items_total} on the list`));
  else metaBits.push(h("span", {}, task.source === "voice" ? "From a voice note" : task.source === "agent" ? `Added by ${task.added_by}` : "Typed by you"));
  metaBits.push(projectButton(task));
  metaBits.push(boardControls(task));
  if (isHeld) {
    metaBits.push(h("button", { class: "btn swap", id: "detail-take-back", onclick: () => setStatus(task.id, "open") }, `Take back from ${task.agent_name}`));
  } else if (!task.on_list) {
    metaBits.push(h("button", { class: "btn swap", id: "detail-to-list", title: "Its notes become the list's instructions",
      onclick: () => { state.focusItemBoxOf = task.id; patch(task.id, { kind: "list" }); } }, "Turn into a list"));
  }

  const notes = h("textarea", { class: "notes", id: "detail-notes", placeholder: "Anything the agent should know: account, budget, who to email..." });
  notes.value = task.notes;
  notes.addEventListener("blur", () => { if (notes.value !== task.notes) patch(task.id, { notes: notes.value }); });

  const toggle = h("button", {
    class: "switch" + (task.for_agents ? " on" : ""), role: "switch", id: "detail-for-agents",
    "aria-checked": String(task.for_agents), "aria-label": "Agents can work on this",
    onclick: () => patch(task.id, { for_agents: !task.for_agents }),
  });
  const gate = projectGateHint(task);

  const actions = [
    h("button", { class: "btn", id: "detail-done", onclick: () => setStatus(task.id, task.status === "done" ? "open" : "done") },
      task.status === "done" ? "Mark not done" : "Mark done"),
    deleteButton(task, deleteQuestion(task)),
  ];

  detail.append(...[
    backBar(),
    task.on_list ? h("button", { class: "crumb", id: "back-to-list", onclick: () => select(task.on_list.id) }, `← ${task.on_list.title}`) : null,
    detailHead(task, actions),
    // The title was shortened from a longer one: what was typed stays a click away.
    task.title_as_given ? h("details", { class: "earlier as-typed", id: "detail-as-typed" },
      h("summary", {}, "As typed"),
      h("div", { class: "earlier-text" }, task.title_as_given)) : null,
    h("div", { class: "d-meta" }, metaBits),
    renderOrigin(task),
    task.on_list && task.on_list.instructions.trim() ? h("details", { class: "from-list", id: "list-instructions", open: true },
      h("summary", {}, "The list's instructions"), h("div", {}, task.on_list.instructions)) : null,
    task.on_list ? null : renderLabels(task),
    renderWhen(task),
    renderDependencies(task),
    task.result && task.status === "done" ? h("div", { class: "block" }, h("div", { class: "label" }, "Result"), h("div", { class: "result-box" }, task.result)) : null,
    task.voice_note ? renderSaid(task) : null,
    h("div", { class: "block" },
      hasAgentNotes(task) ? h("div", { class: "label" }, "Notes for the agent") : null,
      hasAgentNotes(task) ? notes : null,
      h("div", { class: "switch-row" }, toggle,
        h("span", {}, "Agents can work on this"),
        h("span", { class: "switch-hint" }, gate || (task.for_agents ? agentsWaitHint(task) : "Off: agents leave it alone. Turn on to hand it to an agent.")),
      ),
    ),
    renderThread(task),
  ].filter(Boolean));
}

// -- when a task is for: its day, time, whether that is a deadline, and its reminder

// When the phone reminds the owner of a task with a time.
const REMIND_CHOICES = [
  [-1, "No reminder"], [0, "Remind at the time"], [5, "Remind 5 min before"], [15, "Remind 15 min before"],
  [30, "Remind 30 min before"], [60, "Remind 1 hour before"], [1440, "Remind 1 day before"],
];

function renderWhen(task) {
  // What the row last saved (it is not drawn again while only its hint changes).
  const now = () => (state.detail?.id === task.id ? state.detail : task);
  const day = h("input", { type: "date", id: "detail-due-date", class: "when-input", "data-part": OWN_PART, value: task.due_date || "", "aria-label": "The day it is for" });
  day.addEventListener("change", () => { if (day.value !== (now().due_date || "")) changeWhen(now(), { due_date: day.value }); });
  if (!task.due_date) {
    return h("div", { class: "block when", id: "detail-when" }, h("div", { class: "label" }, "When"),
      h("div", { class: "when-row" }, whenWords(task), h("span", { class: "switch-hint" }, "or pick a day"), day));
  }
  const clock = h("input", { type: "time", id: "detail-due-time", class: "when-input", "data-part": OWN_PART, value: task.due_time || "", "aria-label": "The time of day" });
  clock.addEventListener("change", () => { if (clock.value !== (now().due_time || "")) changeWhen(now(), { due_time: clock.value }); });
  const kind = h("select", { id: "detail-due-kind", class: "when-input", "data-part": OWN_PART, "aria-label": "For that day, or due by it", onchange: (event) => changeWhen(now(), { due_kind: event.target.value }) },
    h("option", { value: "on", selected: task.due_kind === "on" }, "On"),
    h("option", { value: "by", selected: task.due_kind === "by" }, "Due by"));
  const choices = REMIND_CHOICES.some(([minutes]) => minutes === (task.remind_minutes_before ?? -1))
    ? REMIND_CHOICES : [...REMIND_CHOICES, [task.remind_minutes_before, `Remind ${task.remind_minutes_before} min before`]];
  const remind = task.due_time ? h("select", { id: "detail-remind", class: "when-input", "data-part": OWN_PART, "aria-label": "When your phone reminds you", title: "When your phone reminds you", onchange: (event) => changeWhen(now(), { remind_minutes_before: Number(event.target.value) }) },
    choices.map(([minutes, words]) => h("option", { value: String(minutes), selected: (task.remind_minutes_before ?? -1) === minutes }, words))) : null;
  const clear = h("button", { type: "button", class: "btn", id: "detail-due-clear", title: "Take its date away", onclick: () => changeWhen(now(), { due_date: "" }) }, "Clear");
  return h("div", { class: "block when", id: "detail-when" }, h("div", { class: "label" }, "When"),
    h("div", { class: "when-row" }, kind, day, clock, remind, clear),
    h("div", { class: "when-row when-retype" }, whenWords(task, "Or type a new time: next Tuesday at 3")),
    h("div", { class: "switch-hint when-hint-row" },
      h("span", { id: "when-hint" }, whenHint(task)),
      task.calendar_link ? h("a", { href: task.calendar_link, target: "_blank", rel: "noopener", id: "when-calendar", title: "Its event on the mlem calendar" }, "On your calendar") : null));
}

// A change made in the When row. While the row keeps its shape (a day, and a time or not), it is left as the owner
// set it, a box they may still be in included, and only its hint says what changed; a day or a time given or taken
// away draws the details again (the reminder's choices come and go with the time).
async function changeWhen(task, changes) {
  const updated = await act(api("PATCH", `/api/tasks/${task.id}`, changes));
  if (!updated) return;
  const isSameShape = Boolean(updated.due_date) === Boolean(task.due_date) && Boolean(updated.due_time) === Boolean(task.due_time);
  if (state.selectedId === updated.id && isSameShape && document.getElementById("when-hint")) {
    state.detail = updated;
    state.detailKey = JSON.stringify(updated);
    keepDetail(updated);
    document.getElementById("when-hint").textContent = whenHint(updated);
  } else if (state.selectedId === updated.id) {
    state.detailKey = JSON.stringify(updated);
    state.detail = updated;
    keepDetail(updated);
    renderDetail();
  }
  refresh();
}

// A task's When box for words, beside the day picker (and under it, for a task with a date): read as the add box
// reads them ("tomorrow at 5", "by Friday"), with what was read shown as they are typed; Enter (or leaving the box with
// something read) keeps it.
function whenWords(task, placeholder = "Type when: tomorrow at 5, by Friday, Nov 20") {
  const box = h("input", {
    type: "text", id: "detail-when-words", class: "when-input when-words", "data-part": OWN_PART, maxlength: "200",
    autocomplete: "off", placeholder, "aria-label": "When it is for, in words",
  });
  const read = h("span", { class: "when-read", id: "when-read", role: "status" });
  let timer = null;
  let sequence = 0;
  let isRead = false;
  const look = async () => {
    const words = box.value.trim();
    const mine = ++sequence;
    if (!words) {
      isRead = false;
      read.textContent = "";
      return;
    }
    const answer = await api("GET", `/api/when?words=1&text=${encodeURIComponent(words)}`).catch(() => null);
    if (mine !== sequence) return;
    isRead = Boolean(answer?.due_date);
    read.classList.toggle("unread", !isRead);
    read.textContent = isRead ? answer.described[0].toUpperCase() + answer.described.slice(1) : "No day or time in that yet";
  };
  let isKept = false;
  const keep = async () => {
    const words = box.value.trim();
    if (!words || isKept) return;
    // Only words that say a day or time are kept: what was read is looked at afresh first.
    clearTimeout(timer);
    await look();
    if (!isRead) {
      read.textContent = "mlem can't read a day or time in that: try “tomorrow at 5” or “by Friday”.";
      return;
    }
    isKept = true;
    try {
      const updated = await api("PATCH", `/api/tasks/${task.id}`, { when: words });
      state.detail = updated;
      state.detailKey = JSON.stringify(updated);
      keepDetail(updated);
      renderDetail();
      refresh();
    } catch (error) {
      isKept = false;
      read.classList.add("unread");
      read.textContent = error.message;
    }
  };
  box.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(look, 150); });
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      keep();
    } else if (event.key === "Escape") {
      box.value = "";
      look();
    }
  });
  box.addEventListener("blur", () => { if (isRead) keep(); });
  return h("span", { class: "when-words-wrap" }, box, read);
}

// What the day and time do: when the phone reminder goes (or that a whole day is in the morning summary).
function whenHint(task) {
  if (task.status === "done") return "Done.";
  const overdue = isOverdue(task) ? "Overdue. " : "";
  if (!task.due_time) return `${overdue}In your 8 AM summary on the day.`;
  if (!task.remind_at) return `${overdue}No reminder.`;
  const remindDay = dayKey(new Date(task.remind_at));
  const clock = momentClock(task.remind_at);
  const at = remindDay === task.due_date ? clock : `${dayText(remindDay, { isLong: true })} at ${clock}`;
  return remindsLater(task) ? `${overdue}Reminder on your phone at ${at}.` : `${overdue}Reminded at ${at}.`;
}

// A task for a day still ahead waits for it before agents may take it.
function agentsWaitHint(task) {
  if (task.due_kind !== "on" || !task.due_date || task.status !== "open") return "";
  const isAhead = task.due_at ? new Date(task.due_at) > new Date() : task.due_date > todayKey();
  return isAhead ? `Agents wait until ${dueText(task, { isLong: true })}.` : "";
}

// When the task's project keeps agents off it, its own switch means nothing: the hint says so.
function projectGateHint(task) {
  const project = projectById(task.project_id);
  if (!project) return "";
  if (!project.agents_may_connect) return `Agents are kept out of the project “${project.name}” (its settings).`;
  if (task.list_id !== null || task.kind === "list") {
    return project.agents_on_lists ? "" : `Agents are kept off the lists in “${project.name}” (its settings).`;
  }
  return project.agents_on_tasks ? "" : `Agents are kept off the tasks in “${project.name}” (its settings).`;
}

// What an agent should know earns its box only where an agent may do the work: the task's own switch is on and its
// project lets agents at it. Something already written there keeps the box, so nothing the owner wrote drops out of sight.
function hasAgentNotes(task) {
  return (task.for_agents && !projectGateHint(task)) || task.notes.trim() !== "";
}

function isEditingDetail() {
  const active = document.activeElement;
  // An empty "Add an item" box holds nothing to lose: the list redraws under it, and it gets the focus back. So does an
  // empty box for adding a blocker.
  if (active && active.id === "add-item" && !active.value) return false;
  if (active && active.classList?.contains("dep-search") && !active.value) {
    state.focusDepSearch = active.id === "deps-search-after" ? "after" : "before";
    return false;
  }
  return active && document.getElementById("detail").contains(active) && (active.matches("textarea, input") || active.isContentEditable);
}

function showDetail(task) {
  const key = JSON.stringify(task);
  state.detail = task;
  keepDetail(task);
  // A tag is seen once the task is on screen: not on a phone showing the list, nor in a hidden window.
  const isOnScreen = document.visibilityState === "visible" && document.getElementById("detail").offsetParent !== null;
  if (task.mentions_you && isOnScreen) markSeen(task.id);
  if (state.editing && state.editing.taskId !== task.id) state.editing = null;
  if (state.addingLabelTo !== null && state.addingLabelTo !== task.id) state.addingLabelTo = null;
  if (key === state.detailKey) return;
  state.detailKey = key;
  if (isEditingDetail()) {
    state.detailStale = true;
    return;
  }
  if (document.activeElement?.id === "add-item" && task.kind === "list") state.focusItemBoxOf = task.id;
  renderDetail();
}

async function loadDetail() {
  if (state.selectedId === null) {
    state.detail = null;
    state.detailKey = "";
    renderDetail();
    return;
  }
  const id = state.selectedId;
  try {
    const detail = await api("GET", `/api/tasks/${id}`);
    // Another task was picked while this one loaded: that one's answer shows instead.
    if (state.selectedId === id) showDetail(detail);
  } catch {
    if (state.selectedId !== id) return;
    state.selectedId = null;
    state.detail = null;
    state.detailKey = "";
    renderDetail();
  }
}

document.getElementById("detail").addEventListener("focusout", () => {
  setTimeout(() => { if (state.detailStale && !isEditingDetail()) renderDetail(); }, 0);
});

// The owner has the task in front of them, so an agent's tag on it has been seen.
async function markSeen(id) {
  if (state.markingSeen.has(id)) return;
  state.markingSeen.add(id);
  const updated = await act(api("POST", `/api/tasks/${id}/seen`));
  state.markingSeen.delete(id);
  if (updated) refresh();
}

// Opening an item shows its details at once from the copy the page keeps, then fetches them afresh in case anything
// changed (an agent's message, say); an item the page has no copy of yet shows once its details come.
function select(id) {
  state.selectedId = id;
  document.body.classList.add("show-detail");
  renderList();
  const known = knownDetail(id);
  if (known) showDetail(known);
  loadDetail();
}

// -- the details of each item, kept so that opening one is instant

// The details last fetched for each item, by its id. The items in the list (and a list's own items) are fetched in the
// background, two at a time, whenever the list changes and one is new or has changed since its copy was kept.
const detailCopies = new Map();
const detailFetches = { queue: [], waiting: new Set(), running: 0 };
// The most items whose details are fetched ahead: the open ones, and those done when Done is unfolded.
const DETAILS_AHEAD = 80;

function keepDetail(detail) {
  const kept = detailCopies.get(detail.id);
  if (!kept || (detail.updated_at || "") >= (kept.updated_at || "")) detailCopies.set(detail.id, detail);
}

// An item's details as kept, with what the list knows of it now laid over them (its title, status, labels, ...).
function knownDetail(id) {
  const kept = detailCopies.get(id);
  if (!kept) return null;
  const row = taskById(id);
  return row && row.updated_at !== kept.updated_at ? { ...kept, ...row } : kept;
}

function fetchDetailsAhead() {
  const isDoneShown = !state.collapsed.has("done");
  const wanted = state.tasks.filter((task) => task.status !== "done" || isDoneShown).slice(0, DETAILS_AHEAD);
  for (const task of wanted) {
    const kept = detailCopies.get(task.id);
    if (detailFetches.waiting.has(task.id) || (kept && kept.updated_at === task.updated_at)) continue;
    detailFetches.waiting.add(task.id);
    detailFetches.queue.push(task.id);
  }
  runDetailFetches();
}

function runDetailFetches() {
  while (detailFetches.running < 2 && detailFetches.queue.length) {
    const id = detailFetches.queue.shift();
    detailFetches.running += 1;
    api("GET", `/api/tasks/${id}`)
      .then(keepDetail, () => detailCopies.delete(id))
      .finally(() => {
        detailFetches.waiting.delete(id);
        detailFetches.running -= 1;
        runDetailFetches();
      });
  }
}

async function patch(id, changes) {
  const updated = await act(api("PATCH", `/api/tasks/${id}`, changes));
  if (updated) {
    if (state.selectedId === id) showDetail(updated);
    refresh();
  }
}

function setStatus(id, status) {
  return patch(id, { status });
}

// -- voice ------------------------------------------------------------------

// A helper reports at least every 5 minutes, so one quiet for longer than this is not running.
const HELPER_QUIET_MS = 7 * 60 * 1000;
const HELPER_STATE_TEXT = {
  starting: "is starting",
  loading: "is loading its speech model",
  ready: "is ready",
  listening: "is listening",
  transcribing: "is writing down what you said",
  sending: "is adding your tasks",
  problem: "needs attention",
};

function helperView(helper) {
  if (!helper) return { dot: "off", text: "Voice from your Mac: set up" };
  const quiet = helper.state === "stopped" || Date.now() - new Date(helper.reported_at).getTime() > HELPER_QUIET_MS;
  if (quiet) return { dot: "off", text: `mlem on your Mac is off · last seen ${formatTime(helper.reported_at)}`, quiet };
  const dot = { problem: "problem", listening: "busy", transcribing: "busy", sending: "busy", loading: "busy", starting: "busy" }[helper.state] || "";
  const text = `mlem on your Mac ${HELPER_STATE_TEXT[helper.state] || helper.state}` + (helper.state === "ready" && helper.hotkey ? ` · ${helper.hotkey}` : "");
  return { dot, text, quiet };
}

async function loadVoiceStatus() {
  const status = document.getElementById("voice-status");
  const data = await api("GET", "/api/voice-helpers").catch(() => null);
  if (!data) return;
  const view = helperView(data.helpers[0]);
  status.replaceChildren(h("span", { class: "dot " + view.dot }), h("span", { class: "voice-text" }, view.text));
  if (document.getElementById("mlem-body")) renderMlem(data.helpers);
}

// Tasks with a time on the owner's Google Calendar: a calendar of their own, "mlem", kept in step one way.
function renderCalendarSection(section) {
  section.append(
    h("h3", {}, "Google Calendar"),
    h("p", {}, "Tasks with a time of day go on a calendar of their own, “mlem”, which shows on top of yours in Google Calendar (its checkbox there hides it). It follows your list one way: change a task here, and its event follows; a change made to the event in Google Calendar is not read back. Tasks with only a day stay off it, and are in your 8 AM summary instead."),
    h("div", { id: "calendar-body" }),
  );
  act(api("GET", "/api/calendar")).then((calendar) => { if (calendar) renderCalendarBody(calendar); });
}

function calendarHint(calendar) {
  if (!calendar.enabled) return "Off: the calendar and its events are left as they are.";
  if (!calendar.is_this_data) return "This is a copy of mlem: it leaves your calendar alone.";
  if (!calendar.can_reach) return "mlem cannot reach your connected Google account from here.";
  if (calendar.problem) return `The last try did not go through, and is tried again shortly: ${calendar.problem}`;
  const synced = calendar.synced_at ? `, brought in step ${formatTime(calendar.synced_at)}` : ", being filled in now";
  return `${plural(calendar.events, "event")} on “${calendar.calendar_name}”${synced}.`;
}

function renderCalendarBody(calendar) {
  const body = document.getElementById("calendar-body");
  if (!body) return;
  body.replaceChildren(
    settingRow({
      id: "calendar-setting", label: "Put tasks with a time on Google Calendar", isOn: calendar.enabled, hint: calendarHint(calendar),
      onToggle: async () => {
        const next = await act(api("PATCH", "/api/calendar", { enabled: !calendar.enabled }));
        if (!next) return;
        renderCalendarBody(next);
        // Filling the calendar takes a moment: what it came to shows once it has.
        setTimeout(async () => { const later = await api("GET", "/api/calendar").catch(() => null); if (later) renderCalendarBody(later); }, 4000);
      },
    }),
    h("p", {}, h("a", { href: "https://calendar.google.com/", target: "_blank", rel: "noopener", id: "open-google-calendar" }, "Open Google Calendar")),
  );
}

function renderVoiceSection(section) {
  section.append(...[
    h("h3", {}, "Voice from your Mac"),
    h("p", {}, "Press Control-Option-V on your Mac, say what you need to do, and it lands here as separate tasks. Your voice is turned into text on your Mac; only the text comes here."),
    renderPauseSetting(),
    h("div", { id: "mlem-body" }),
  ].filter(Boolean));
  act(api("GET", "/api/voice-helpers")).then((data) => { if (data) renderMlem(data.helpers); });
}

// In mlem's Mac app: how long mlem on this Mac waits in quiet before it ends what is being said. mlem there keeps it
// (in its settings.json) and uses it from the next recording; the app passes the choice on and the value back.
const PAUSE_CHOICES = [1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 8, 10];
const PAUSE_HINT = "Pause this long and mlem takes what you said. Click the mic again, or press Control-Option-V, to end sooner.";

function renderPauseSetting() {
  if (!IN_MAC_APP || typeof window.mlemMac.setPause !== "function") return null;
  const choice = h("select", {
    id: "voice-pause", class: "when-input", "data-part": OWN_PART, "aria-label": "How long a pause ends what you say",
    onchange: (event) => askForPause(Number(event.target.value)),
  });
  const row = h("div", { class: "field", id: "voice-pause-field" },
    h("div", { class: "label" }, "Stop listening after a pause of"),
    choice,
    h("p", { class: "muted", id: "voice-pause-hint" }, PAUSE_HINT));
  // What mlem on the Mac uses now arrives with what it is doing.
  setTimeout(showPauseSetting);
  window.mlemMac.askVoiceState?.();
  return row;
}

function showPauseSetting(problem = "") {
  const choice = document.getElementById("voice-pause");
  if (!choice) return;
  const now = voice.pause;
  const values = now === null || PAUSE_CHOICES.includes(now) ? PAUSE_CHOICES : [...PAUSE_CHOICES, now].sort((a, b) => a - b);
  choice.replaceChildren(...(now === null ? [h("option", { value: "" }, "…")] : []),
    ...values.map((seconds) => h("option", { value: String(seconds), selected: seconds === now }, `${seconds} seconds`)));
  choice.disabled = now === null && Boolean(problem);
  document.getElementById("voice-pause-hint").textContent = problem || PAUSE_HINT;
}

function askForPause(seconds) {
  clearTimeout(voice.unanswered);
  voice.unanswered = setTimeout(() => {
    voice.unanswered = null;
    showPauseSetting("mlem's voice helper is not running on this Mac, so this could not be changed. Start it from mlem.app in your mlem folder (the microphone in the menu bar), then try again.");
  }, VOICE_ANSWER_MS);
  window.mlemMac.setPause(seconds);
}

async function renderMlem(helpers) {
  const body = document.getElementById("mlem-body");
  if (!body) return;
  const keepSetup = document.getElementById("setup-area");
  const parts = helpers.map((helper) => {
    const view = helperView(helper);
    return h("div", { class: "helper-card" },
      h("div", { class: "helper-head" }, h("span", { class: "dot " + view.dot }), helper.device),
      h("p", { class: "helper-state" }, view.quiet
        ? `Not running. Last heard from ${formatTime(helper.reported_at)}. It starts by itself when you log in; to start it now, open mlem.app in your mlem folder on your Mac, or run: bash ~/mlem/start.sh`
        : `${view.text}.` + (helper.detail ? ` ${helper.detail}` : "")),
      h("div", { class: "helper-meta" }, [
        helper.hotkey ? `Starts listening with ${helper.hotkey}` : null,
        helper.speech_model ? `Speech model: ${helper.speech_model}` : null,
        `Last report ${formatTime(helper.reported_at)}`,
      ].filter(Boolean).join(" · ")),
    );
  });
  const notes = await api("GET", "/api/voice-notes?limit=5").catch(() => null);
  if (!body.isConnected) return;
  if (notes?.voice_notes?.length) {
    parts.push(h("div", { class: "field" }, h("div", { class: "label" }, "Recent voice notes"),
      h("ul", { class: "notes-list" }, notes.voice_notes.map((note) => h("li", {},
        h("a", { href: "#", onclick: (event) => { event.preventDefault(); openVoiceNote(note.id); } },
          note.text.length > 140 ? note.text.slice(0, 137) + "..." : note.text),
        h("span", { class: "when" }, `${formatTime(note.heard_at)} · ${note.task_ids.length} task${note.task_ids.length === 1 ? "" : "s"}`),
      )))));
  }
  if (!helpers.length) {
    parts.push(h("ol", { class: "setup-steps" },
      h("li", {}, "Create your setup command below."),
      h("li", {}, "Open Terminal (or any terminal app) on your Mac, paste it, and press Return."),
      h("li", {}, "mlem installs itself on your Mac as its own app, downloads its speech model (about 1.6 GB, once), and appears in your menu bar. When your Mac asks to let mlem use the microphone, click Allow."),
    ));
  }
  const setup = keepSetup || h("div", { id: "setup-area" },
    h("button", { class: "btn" + (helpers.length ? "" : " primary"), id: "create-setup", onclick: createSetupCommand },
      helpers.length ? "Create a new setup command" : "Create your setup command"));
  parts.push(setup);
  body.replaceChildren(...parts);
}

async function createSetupCommand() {
  const area = document.getElementById("setup-area");
  const button = document.getElementById("create-setup");
  button.disabled = true;
  const invite = await act(api("POST", "/api/agent-access/invites", { name_hint: "mlem, the voice helper on your Mac" }));
  button.disabled = false;
  if (!invite) return;
  const command = `bash ~/mlem/install.sh ${invite.code}`;
  const until = new Date(invite.expires_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  area.replaceChildren(h("div", { class: "field" },
    h("div", { class: "label" }, "Paste this into Terminal on your Mac"),
    h("div", { class: "copy-row" }, h("code", { id: "setup-command" }, command), copyButton(command)),
    h("p", { class: "muted" }, `The code in it works once, until ${until}. It gives mlem its own key, which can add to this list and nothing else; you can revoke it in Settings, under Agents.`),
    h("button", { class: "btn", id: "create-setup", onclick: createSetupCommand }, "Expired or used? Create a new setup command"),
  ));
}

setInterval(loadVoiceStatus, 60 * 1000);

// mlem's own app on the owner's Macs: a code from here connects one to act as them, and each can be disconnected.
function renderMacSection(section) {
  section.append(
    h("h3", {}, "mlem for Mac"),
    h("p", {}, "mlem's own app on your Mac: your list in a window of its own, in your Dock, and the links to tasks, lists, sticky notes and projects open in it. Your Mac makes it from your mlem folder and puts it in your Applications folder. It reaches your list with the key of mlem's voice helper on that Mac, so set that up first, under Voice from your Mac."),
    h("div", { id: "mac-body" }),
  );
  act(api("GET", "/api/macs")).then((data) => { if (data) renderMacBody(data.macs); });
}

function renderMacBody(macs) {
  const body = document.getElementById("mac-body");
  if (!body) return;
  const keepCode = document.getElementById("mac-code-area");
  body.replaceChildren(...[
    ...macs.map((mac) => h("div", { class: "helper-card mac-card", "data-agent": mac.agent_id },
      h("div", { class: "helper-head" }, h("span", { class: "dot" + (mac.is_open ? "" : " off") }), mac.device),
      h("p", { class: "helper-state" }, mac.is_open ? "Open now." : `Not open. Last seen ${formatTime(mac.seen_at)}.`),
      h("div", { class: "helper-meta" }, `Connected ${formatTime(mac.connected_at)} · acts as you, with the key “${mac.name}”`),
      h("button", { class: "btn mac-disconnect", onclick: () => disconnectMac(mac) }, "Disconnect"),
    )),
    macs.length ? null : h("ol", { class: "setup-steps" },
      h("li", {}, "On your Mac, open mlem from your Applications folder."),
      h("li", {}, "Get a code below, and type it into mlem's window there."),
    ),
    keepCode || h("div", { id: "mac-code-area" },
      h("button", { class: "btn" + (macs.length ? "" : " primary"), id: "create-mac-code", onclick: createMacCode },
        macs.length ? "Connect another Mac" : "Get a code")),
  ].filter(Boolean));
}

async function createMacCode() {
  const area = document.getElementById("mac-code-area");
  const button = document.getElementById("create-mac-code");
  button.disabled = true;
  const made = await act(api("POST", "/api/mac/codes"));
  button.disabled = false;
  if (!made) return;
  const until = new Date(made.expires_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  area.replaceChildren(h("div", { class: "field" },
    h("div", { class: "label" }, "Type this into mlem's window on your Mac"),
    h("div", { class: "copy-row" }, h("code", { id: "mac-code" }, made.code), copyButton(made.code, "copy-mac-code")),
    h("p", { class: "muted" }, `It works once, until ${until}. The Mac it connects can then do anything here that you can; you can disconnect it here.`),
    h("button", { class: "btn", id: "create-mac-code", onclick: createMacCode }, "Expired or used? Get a new code"),
  ));
  waitForMac(made.code);
}

// Once the code is typed in on the Mac, the Mac shows here (checked for as long as the code works).
async function waitForMac(code, triesLeft = 300) {
  const area = document.getElementById("mac-code-area");
  if (!area?.isConnected || document.getElementById("mac-code")?.textContent !== code || triesLeft <= 0) return;
  const before = document.querySelectorAll(".mac-card").length;
  const data = await api("GET", "/api/macs").catch(() => null);
  if (data && data.macs.length > before) {
    area.remove();
    renderMacBody(data.macs);
    showToast(`Connected mlem on ${data.macs[0].device}`);
    return;
  }
  setTimeout(() => waitForMac(code, triesLeft - 1), 3000);
}

async function disconnectMac(mac) {
  if (!confirm(`Disconnect mlem's app on ${mac.device}? It stops acting as you; the voice helper there keeps adding what you say.`)) return;
  const done = await act(api("DELETE", `/api/macs/${encodeURIComponent(mac.agent_id)}`));
  if (!done) return;
  const data = await act(api("GET", "/api/macs"));
  if (data) renderMacBody(data.macs);
}

async function openVoiceNote(id) {
  const note = await act(api("GET", `/api/voice-notes/${id}`));
  if (!note) return;
  if (note.sticky_note_ids.length && board.isStale) await act(loadNotes());
  const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
  const became = [
    note.task_ids.length ? plural(note.task_ids.length, "task") : null,
    note.sticky_note_ids.length ? plural(note.sticky_note_ids.length, "sticky note") : null,
  ].filter(Boolean);
  const outcome = {
    split: `Became ${became.join(" and ") || "nothing that is still here"}.`,
    empty: "Nothing to do was heard in it.",
    failed: `It could not be split, so it was kept whole as one task. (${note.split_detail})`,
    pending: "It has not been turned into tasks yet.",
  }[note.split_status];
  const tasks = note.task_ids.map((taskId) => state.tasks.find((task) => task.id === taskId)).filter(Boolean);
  document.getElementById("voice-note-body").replaceChildren(...[
    h("div", { class: "said" }, `“${note.text}”`),
    h("div", { class: "said-src" }, `Heard${note.device ? ` on ${note.device}` : ""} · ${formatTime(note.heard_at)}`),
    h("p", { class: "note-outcome" }, outcome),
    tasks.length ? h("ul", { class: "note-tasks" }, tasks.map((task) => h("li", {},
      h("a", { href: "#", onclick: (event) => { event.preventDefault(); closeOverlay("voice-note"); setView("tasks"); select(task.id); } }, task.title)))) : null,
    note.sticky_note_ids.length ? h("ul", { class: "note-tasks" }, note.sticky_note_ids.map((noteId) => h("li", {},
      h("a", { href: "#", onclick: (event) => { event.preventDefault(); closeOverlay("voice-note"); showNoteOnBoard(noteId); } },
        noteById(noteId)?.text || "A sticky note")))) : null,
    h("details", { class: "raw" },
      h("summary", {}, "As it arrived"),
      h("pre", {}, JSON.stringify(note.raw, null, 2)),
    ),
  ].filter(Boolean));
  document.getElementById("voice-note").classList.add("show");
}

// -- settings ------------------------------------------------------------------

// The settings window: its sections down the side, the chosen one beside them. A section draws itself into the
// (emptied) section pane each time it is shown; a new setting goes into a section here, or a section of its own.
const SETTINGS_SECTIONS = [
  { id: "agents", title: "Agents", render: renderAgentsSection },
  { id: "projects", title: "Projects", render: renderProjectsSection },
  { id: "calendar", title: "Calendar", render: renderCalendarSection },
  { id: "voice", title: "Voice from your Mac", render: renderVoiceSection },
  { id: "mac", title: "mlem for Mac", render: renderMacSection },
];

// A task's (or a list's) own settings, from the gear beside its name: the same window, its own sections.
const TASK_SETTINGS_SECTIONS = [
  { id: "agents", title: "Agents", render: renderTaskAgentsSection },
  { id: "board", title: "Board & Stickies", render: renderTaskBoardSection },
  { id: "danger", title: "Danger zone", render: renderTaskDangerSection },
];

// A project's own settings, from the projects page: what agents may do in it, its board, and its danger zone.
const PROJECT_SETTINGS_SECTIONS = [
  { id: "page", title: "Project page", render: renderProjectPageSection },
  { id: "agents", title: "Agents", render: renderProjectAgentsSection },
  { id: "board", title: "Stickies & Whiteboard", render: renderProjectBoardSection },
  { id: "danger", title: "Danger zone", render: renderProjectDangerSection },
];

// mlem's settings (no task and no project), a task's, or a project's. With no section named, mlem's open where they
// were left, a task's or a project's where they were left while it is the same one, else on their first.
function openSettings(sectionId = null, taskId = null, projectId = null) {
  const task = taskId === null ? null : taskById(taskId);
  if (taskId !== null && !task) return;
  const project = projectId === null ? null : projectById(projectId);
  if (projectId !== null && !project) return;
  const sections = task ? TASK_SETTINGS_SECTIONS : project ? PROJECT_SETTINGS_SECTIONS : SETTINGS_SECTIONS;
  const isSame = state.settingsTask === taskId && state.settingsProject === projectId;
  const wanted = sectionId ?? (task || project ? (isSame ? state.settingsSection : null) : state.mainSettingsSection);
  const shown = sections.find((section) => section.id === wanted) || sections[0];
  state.settingsTask = taskId;
  state.settingsProject = projectId;
  state.settingsSection = shown.id;
  if (!task && !project) state.mainSettingsSection = shown.id;
  const title = document.getElementById("settings-title");
  title.replaceChildren(...(task ? [`Settings for “${task.title}”`]
    : project && shown.id === "page" ? [projectGlyph(project), ` ${project.name}`]
    : project ? [projectGlyph(project), ` Settings for the project “${project.name}”`] : ["Settings"]));
  document.getElementById("settings-nav").replaceChildren(...sections.map((section) => h("button", {
    type: "button", class: section.id === shown.id ? "on" : "", "data-section": section.id,
    "aria-current": section.id === shown.id ? "page" : null,
    onclick: () => openSettings(section.id, taskId, projectId),
  }, section.title)));
  const pane = document.getElementById("settings-section");
  pane.dataset.section = shown.id;
  pane.replaceChildren();
  shown.render(pane, task || project);
  document.getElementById("settings").classList.add("show");
}

// Draw the section showing again, once what it shows has changed (and only while the window is open).
function redrawSettings() {
  if (!document.getElementById("settings").classList.contains("show")) return;
  if (state.settingsTask !== null && !taskById(state.settingsTask)) {
    closeOverlay("settings");
    return;
  }
  if (state.settingsProject !== null && !projectById(state.settingsProject)) {
    closeOverlay("settings");
    return;
  }
  openSettings(state.settingsSection, state.settingsTask, state.settingsProject);
}

// One setting: a switch, what it does, and a line on what it means now.
function settingRow({ id, label, isOn, hint, onToggle }) {
  return h("div", { class: "setting" },
    h("div", { class: "switch-row" },
      h("button", {
        class: "switch" + (isOn ? " on" : ""), role: "switch", id, "aria-checked": String(isOn), "aria-label": label,
        onclick: onToggle,
      }),
      h("span", {}, label)),
    hint ? h("p", { class: "muted setting-hint" }, hint) : null);
}

async function changeTask(task, changes) {
  const updated = await act(api("PATCH", `/api/tasks/${task.id}`, changes));
  if (!updated) return;
  if (state.selectedId === task.id) showDetail(updated);
  await refresh();
  redrawSettings();
}

// Put what a section shows into its pane, leaving out what does not apply (null).
function fill(pane, ...parts) {
  pane.append(...parts.filter(Boolean));
}

// -- a task's own settings

function renderTaskAgentsSection(pane, task) {
  const what = task.kind === "list" ? "list" : "task";
  fill(pane,
    h("h3", {}, "Agents"),
    h("p", {}, `Which agents may work on this ${what}, and use its own board and sticky notes.`),
    settingRow({
      id: "task-setting-for-agents", label: `Agents can work on this ${what}`, isOn: task.for_agents,
      hint: task.for_agents ? "Agents may pick it up." : "Off: agents leave it alone.",
      onToggle: () => changeTask(task, { for_agents: !task.for_agents }),
    }),
    task.board !== "none" ? settingRow({
      id: "task-setting-agents-on-stickies", label: "Agents can read and change its sticky notes", isOn: task.agents_on_stickies,
      onToggle: () => changeTask(task, { agents_on_stickies: !task.agents_on_stickies }),
    }) : null,
    hasWhiteboard(task) ? settingRow({
      id: "task-setting-agents-on-whiteboard", label: "Agents can read and draw on its board", isOn: task.agents_on_whiteboard,
      onToggle: () => changeTask(task, { agents_on_whiteboard: !task.agents_on_whiteboard }),
    }) : null,
    task.board === "none" ? h("p", { class: "muted setting-hint" }, `It has no board or stickies yet; once it does, they can be closed to agents here.`) : null,
  );
}

function renderTaskBoardSection(pane, task) {
  fill(pane,
    h("h3", {}, "Board & Stickies"),
    h("p", {}, "Its own board and sticky notes, apart from the ones everyone shares."),
    hasWhiteboard(task) ? settingRow({
      id: "task-setting-notes-on-whiteboard", label: "Show sticky notes on its board", isOn: task.notes_on_whiteboard,
      hint: task.notes_on_whiteboard ? "" : "Its board shows only what is drawn on it; its notes are kept.",
      onToggle: () => changeTask(task, { notes_on_whiteboard: !task.notes_on_whiteboard }),
    }) : null,
    hasWhiteboard(task) && hasStickies(task) ? null : h("div", { class: "d-board" },
      hasStickies(task) ? null : h("button", { class: "btn", id: "task-setting-add-stickies",
        onclick: () => { closeOverlay("settings"); addBoard(task, "stickies"); } }, "+ Stickies"),
      hasWhiteboard(task) || !whiteboardOffered() ? null : h("button", { class: "btn", id: "task-setting-add-whiteboard",
        onclick: () => { closeOverlay("settings"); addBoard(task, "whiteboard"); } }, "+ Board")),
  );
}

function renderTaskDangerSection(pane, task) {
  const remove = async (part) => {
    const isLast = task.board === part;
    const asked = part === "whiteboard"
      ? `Remove the board of “${task.title}”? Everything drawn on it is deleted${isLast ? ", and so are its sticky notes" : ""}.`
      : `Remove the stickies of “${task.title}”? Its sticky notes are deleted, off its board too.`;
    if (!confirm(`${asked}\n\nThis cannot be undone.`)) return;
    const updated = await act(api("DELETE", `/api/tasks/${task.id}/board/${part}`));
    if (!updated) return;
    if (state.selectedId === task.id) showDetail(updated);
    await refresh();
    redrawSettings();
  };
  fill(pane,
    h("h3", { class: "danger-title" }, "Danger zone"),
    h("p", {}, "Removing is for good: what was on it cannot be had back."),
    task.board === "none" ? h("p", { class: "muted" }, "Nothing to remove: it has no board or stickies.") : null,
    hasStickies(task) ? h("div", { class: "danger-row" },
      h("div", {}, h("b", {}, "Remove its stickies"), h("div", { class: "muted" }, "Deletes its sticky notes, from its board too.")),
      h("button", { class: "btn danger", id: "task-remove-stickies", onclick: () => remove("stickies") }, "Remove stickies")) : null,
    hasWhiteboard(task) ? h("div", { class: "danger-row" },
      h("div", {}, h("b", {}, "Remove its board"), h("div", { class: "muted" },
        hasStickies(task) ? "Deletes everything drawn on it; its sticky notes stay on Stickies." : "Deletes everything drawn on it, and its sticky notes.")),
      h("button", { class: "btn danger", id: "task-remove-whiteboard", onclick: () => remove("whiteboard") }, "Remove board")) : null,
  );
}

// -- etch, the design-chat app whose projects are mlem's projects

// etch's page for a project: etch's own address beside mlem's (mlem's host with etch's label in place of its first
// one), or, on a page reached by a bare host, etch's address inside the workspace. null with no etch in the workspace.
function etchLink(projectId) {
  const place = state.etch;
  if (!place || !place.label) return null;
  const host = location.hostname;
  const isBare = !host.includes(".") || /^[\d.]+$/.test(host) || host.includes(":");
  if (isBare) return place.local_url ? `${place.local_url.replace(/\/$/, "")}/?project=${projectId}` : null;
  const rest = location.host.split(".").slice(1).join(".");
  return `${location.protocol}//${place.label}.${rest}/?project=${projectId}`;
}

// A plain link to etch's page for a project (the workspace routes it to etch's window); none with no etch.
function openInEtch(project, id, extraClass = "") {
  const href = etchLink(project.id);
  if (!href) return null;
  return h("a", { class: `btn open-in-etch ${extraClass}`.trim(), id, href, target: "_blank", rel: "noopener",
    title: `Open ${project.name} in etch, where you design it with an agent` }, "Open in etch");
}

// Follow a link as a click on it would, so the workspace routes it as it routes the page's own links.
function followLink(href) {
  const link = h("a", { href, target: "_blank", rel: "noopener", hidden: true });
  document.body.append(link);
  link.click();
  link.remove();
}

// The chip's own menu (right-click, or a long press): this project's page, Open in etch, and every project.
function openProjectChipMenu(event) {
  event.preventDefault();
  const project = currentProject();
  if (!project) return;
  const href = etchLink(project.id);
  showMenu({ x: event.clientX, y: event.clientY }, [
    { label: "This project's page", run: () => openSettings("page", null, project.id) },
    href ? { label: "Open in etch", run: () => followLink(href) } : null,
    "-",
    { label: "Every project", run: openProjects },
    { label: "This project's settings", run: () => openSettings("agents", null, project.id) },
  ]);
}

// A project's page: what is in it, Open in etch, what its designs look like now (from etch), and its open tasks.
function renderProjectPageSection(pane, project) {
  const tasks = h("ul", { class: "page-tasks", id: "project-page-tasks" }, h("li", { class: "muted" }, "Loading…"));
  const screens = h("div", { class: "page-screens", id: "project-page-screens" });
  fill(pane,
    h("div", { class: "page-head" },
      h("div", { class: "project-counts muted" }, projectCounts(project)),
      openInEtch(project, "project-page-etch", "primary")),
    screens,
    h("h3", { class: "page-label" }, "Tasks"),
    tasks,
  );
  fillProjectScreens(screens, project);
  fillProjectTasks(tasks, project);
}

async function fillProjectTasks(list, project) {
  const data = await api("GET", `/api/tasks?project=${project.id}&status=active`).catch(() => null);
  if (!data) {
    list.replaceChildren(h("li", { class: "muted" }, "Could not load its tasks."));
    return;
  }
  const top = data.tasks.filter((task) => task.list_id === null);
  if (!top.length) {
    list.replaceChildren(h("li", { class: "muted" }, "Nothing open."));
    return;
  }
  const itemsOf = (listing) => data.tasks.filter((task) => task.list_id === listing.id);
  const row = (task) => h("li", { "data-task-id": task.id },
    h("button", { type: "button", class: "link-button page-task", onclick: () => openTaskFromPage(task) },
      h("span", { class: "code" }, task.code), " ", task.title),
    task.kind === "list" ? h("span", { class: "muted small" }, ` ${task.items_done} of ${task.items_total} done`) : null,
    fromEtchMark(task),
    task.kind === "list" && itemsOf(task).length ? h("ul", {}, itemsOf(task).map((item) => row(item))) : null);
  list.replaceChildren(...top.map((task) => row(task)));
}

async function openTaskFromPage(task) {
  closeOverlay("settings");
  if (task.project_id !== state.projectId) await setProject(task.project_id, { isQuiet: true });
  if (state.view !== "tasks") await setView("tasks");
  select(task.id);
}

const STAGE_TEXT = { sketch: "Sketch on the canvas", mock: "Clickable mock", app: "Working app" };

// What the project's designs look like now: each design etch put on the page, its stage, its screenshots in a row
// (a click shows one big), and Open in etch.
async function fillProjectScreens(box, project) {
  const data = await api("GET", `/api/projects/${project.id}/screens`).catch(() => null);
  if (!data || !data.designs.length) {
    box.replaceChildren();
    return;
  }
  box.replaceChildren(
    h("h3", { class: "page-label" }, "What it looks like now"),
    h("div", { class: "designs" }, data.designs.map((design) => {
      const href = design.link || etchLink(project.id);
      return h("div", { class: "design", "data-design-key": design.design_key },
        h("div", { class: "design-head" },
          h("span", { class: "design-name" }, design.design_name),
          h("span", { class: `stage-chip ${design.stage}` }, STAGE_TEXT[design.stage] || design.stage),
          href ? h("a", { class: "design-etch", href, target: "_blank", rel: "noopener" }, "Open in etch") : null),
        design.screenshots.length
          ? h("div", { class: "shot-row" }, design.screenshots.map((shot) => h("button", {
              type: "button", class: "shot", title: shot.caption ? `${shot.caption}: see it big` : "See it big",
              onclick: () => showScreenshot(shot, design),
            }, h("img", { src: shot.url, alt: shot.caption || design.design_name, loading: "lazy" }),
              shot.caption ? h("span", { class: "shot-caption" }, shot.caption) : null)))
          : h("div", { class: "muted small" }, "No screenshots yet."));
    })),
  );
}

// One screenshot, big, over everything; a click or Escape puts it away.
function showScreenshot(shot, design) {
  document.getElementById("shot-viewer")?.remove();
  const viewer = h("div", { class: "shot-viewer", id: "shot-viewer", role: "dialog", "aria-label": shot.caption || design.design_name },
    h("figure", {},
      h("img", { src: shot.url, alt: shot.caption || design.design_name }),
      h("figcaption", {}, [design.design_name, shot.caption].filter(Boolean).join(" · "))));
  const close = () => { viewer.remove(); document.removeEventListener("keydown", onKey, true); };
  const onKey = (event) => { if (event.key === "Escape") { event.stopPropagation(); close(); } };
  viewer.addEventListener("click", close);
  document.addEventListener("keydown", onKey, true);
  document.body.append(viewer);
}

// -- a project's own settings

function renderProjectAgentsSection(pane, project) {
  const isOpen = project.agents_may_connect;
  fill(pane,
    h("h3", {}, "Agents"),
    h("p", {}, `What agents may do in “${project.name}”. Each task and list still has its own “Agents can work on this” switch; these say whether that switch means anything here.`),
    settingRow({
      id: "project-setting-connect", label: "Agents can connect to this project", isOn: isOpen,
      hint: isOpen ? "Agents see this project's tasks, lists and boards, as the settings below allow." : "Off: agents see nothing of this project. Any task an agent held here was taken back.",
      onToggle: () => changeProjectSetting(project, { agents_may_connect: !isOpen }),
    }),
    settingRow({
      id: "project-setting-tasks", label: "Agents can work on its tasks", isOn: project.agents_on_tasks,
      hint: isOpen ? (project.agents_on_tasks ? "A task you hand over here is open to agents." : "Off: agents leave every task here alone, whatever its own switch says.") : "Agents are kept out of the whole project above.",
      onToggle: () => changeProjectSetting(project, { agents_on_tasks: !project.agents_on_tasks }),
    }),
    settingRow({
      id: "project-setting-lists", label: "Agents can work through its lists", isOn: project.agents_on_lists,
      hint: isOpen ? (project.agents_on_lists ? "A list you hand over here is worked through item by item." : "Off: agents leave every list here alone, whatever its own switch says.") : "Agents are kept out of the whole project above.",
      onToggle: () => changeProjectSetting(project, { agents_on_lists: !project.agents_on_lists }),
    }),
    settingRow({
      id: "project-setting-whiteboard", label: "Agents can connect to its whiteboard", isOn: project.agents_on_whiteboard,
      hint: isOpen ? (project.agents_on_whiteboard ? "Agents read and draw on this project's whiteboard." : "Off: agents can neither see nor change what is drawn on it.") : "Agents are kept out of the whole project above.",
      onToggle: () => changeProjectSetting(project, { agents_on_whiteboard: !project.agents_on_whiteboard }),
    }),
    settingRow({
      id: "project-setting-stickies", label: "Agents can read and change its sticky notes", isOn: project.agents_on_stickies,
      hint: isOpen ? (project.agents_on_stickies ? "" : "Off: agents can neither see nor add sticky notes here. Your Mac's note box still adds them.") : "Agents are kept out of the whole project above.",
      onToggle: () => changeProjectSetting(project, { agents_on_stickies: !project.agents_on_stickies }),
    }),
  );
}

function renderProjectBoardSection(pane, project) {
  fill(pane,
    h("h3", {}, "Stickies & Whiteboard"),
    h("p", {}, `The board of “${project.name}”, under the Stickies and Whiteboard tabs while it shows. A task's own board has its own settings, under the gear beside its name.`),
    settingRow({
      id: "project-setting-notes-on-whiteboard", label: "Show sticky notes on the whiteboard", isOn: project.notes_on_whiteboard,
      hint: project.notes_on_whiteboard
        ? "Its sticky notes sit on the whiteboard among what is drawn there, and stay in step with Stickies."
        : "The whiteboard shows only what is drawn on it. The notes are kept, and Stickies still shows them.",
      onToggle: () => changeProjectSetting(project, { notes_on_whiteboard: !project.notes_on_whiteboard }),
    }),
  );
}

function renderProjectDangerSection(pane, project) {
  const open = [];
  if (project.tasks_open) open.push(`${plural(project.tasks_open, "task")} not done`);
  if (project.lists_open) open.push(`${plural(project.lists_open, "list")} not done`);
  fill(pane,
    h("h3", { class: "danger-title" }, "Danger zone"),
    h("p", {}, "What is done here cannot be undone."),
    open.length ? h("p", { class: "warn", id: "project-danger-open" }, `“${project.name}” still has ${open.join(" and ")}.`) : null,
    h("div", { class: "danger-row" },
      h("div", {}, h("b", {}, "Purge this project"), h("div", { class: "muted" }, "Deletes every task and list in it, its sticky notes and everything on its whiteboard. The project stays, empty, with its settings.")),
      h("button", { class: "btn danger", id: "project-purge", onclick: () => purgeProject(project) }, "Purge")),
    project.is_default
      ? h("div", { class: "danger-row" },
          h("div", {}, h("b", {}, "The default project"), h("div", { class: "muted", id: "project-default-note" }, "This is the default project: it is always here and cannot be deleted. Purge it to empty it.")))
      : h("div", { class: "danger-row" },
          h("div", {}, h("b", {}, "Delete this project"), h("div", { class: "muted" }, "Deletes the project with everything in it.")),
          h("button", { class: "btn danger", id: "project-delete", onclick: async () => {
            const was = project.id;
            await deleteProject(project);
            if (!projectById(was)) closeOverlay("settings");
          } }, "Delete")),
  );
}

async function changeProjectSetting(project, changes) {
  const updated = await act(api("PATCH", `/api/projects/${project.id}`, changes));
  if (!updated) return;
  await loadProjects();
  await refresh();
  redrawSettings();
}

// -- mlem's own settings: the projects

function renderProjectsSection(pane) {
  fill(pane,
    h("h3", {}, "Projects"),
    h("p", {}, "Your tasks, lists, sticky notes and whiteboards are grouped into projects. The default project is always here and cannot be deleted; rename it (or any project) here, and give it a colour, icon, short code and labels on the projects page."),
    h("ul", { class: "projects-list", id: "settings-projects" }, state.projects.map((project) => {
      const name = h("input", { class: "text-input project-rename", "data-part": OWN_PART, "aria-label": `Name of ${project.name}`, maxlength: "80" });
      name.value = project.name;
      const save = () => { const value = name.value.trim(); if (value && value !== project.name) changeProject(project, { name: value }); else name.value = project.name; };
      name.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); name.blur(); } });
      name.addEventListener("blur", save);
      return h("li", { "data-project-id": project.id },
        projectGlyph(project, "small"),
        name,
        project.is_default ? h("span", { class: "default-badge" }, "Default") : null,
        h("button", { class: "btn", onclick: () => openSettings(null, null, project.id) }, "Settings"));
    })),
    h("div", { class: "section-foot" },
      h("button", { class: "btn primary", id: "see-projects", onclick: () => { closeOverlay("settings"); openProjects(); } }, "See every project")),
  );
}

// -- agents -------------------------------------------------------------------

function renderAgentsSection(section) {
  section.append(
    h("h3", {}, "Agents"),
    h("p", {}, "Agents work through the tasks you hand them, and read, add to, and draw on your sticky notes board, from outside Imbue Studio. Each agent gets its own key, which opens mlem and nothing else in your workspace. Revoke a key and that agent is out."),
    h("div", { id: "connect-body" }),
    h("div", { class: "section-foot" },
      h("button", { class: "btn primary", id: "create-key", onclick: createKey }, "Create a key for a new agent")),
  );
  loadAgents();
}

async function loadAgents() {
  const body = document.getElementById("connect-body");
  if (!body) return;
  body.replaceChildren(h("p", {}, "Loading..."));
  let access;
  try {
    access = await api("GET", "/api/agent-access");
  } catch (error) {
    body.replaceChildren(h("p", { class: "warn" }, error.message));
    return;
  }
  if (!body.isConnected) return;
  const parts = [];
  if (!access.is_published) {
    parts.push(h("p", { class: "warn" }, "Your workspace isn't shared right now, so outside agents can't reach it. Turn sharing on from the Share panel in Imbue Studio."));
  }
  if (access.mcp_url) {
    parts.push(
      h("div", { class: "field" }, h("div", { class: "label" }, "MCP server (for Claude Code, Codex, Cursor)"),
        h("div", { class: "copy-row" }, h("code", { id: "mcp-url" }, access.mcp_url), copyButton(access.mcp_url))),
      h("div", { class: "field" }, h("div", { class: "label" }, "API, with a description of every route"),
        h("div", { class: "copy-row" }, h("code", {}, access.api_schema_url), copyButton(access.api_schema_url))),
    );
  }
  const agents = access.agents.length
    ? h("ul", { class: "agents-list" }, access.agents.map((agent) => h("li", { "data-agent-id": agent.agent_id },
        h("span", { class: "who" }, agent.name),
        h("span", { class: "when" }, agent.last_seen_at ? `active ${formatTime(agent.last_seen_at)}` : "not connected yet"),
        h("button", {
          class: "btn danger",
          onclick: async () => {
            if (!confirm(`Revoke ${agent.name}'s key? It will no longer reach this list.`)) return;
            if (await act(api("DELETE", `/api/agent-access/agents/${encodeURIComponent(agent.agent_id)}`))) loadAgents();
          },
        }, "Revoke"))))
    : h("p", { class: "muted" }, "No agent has a key yet.");
  parts.push(h("div", { class: "field" }, h("div", { class: "label" }, "Agents with a key"), agents));
  parts.push(h("div", { id: "invite-area" }));
  body.replaceChildren(...parts);
}

async function createKey() {
  const area = document.getElementById("invite-area");
  if (!area) return;
  const name = h("input", { class: "text-input", id: "invite-name", placeholder: "Which agent is this? For example: Claude Code on my MacBook", maxlength: "80" });
  const go = h("button", { class: "btn primary", id: "invite-go" }, "Create key");
  area.replaceChildren(h("div", { class: "field" }, h("div", { class: "label" }, "New key"), h("div", { class: "copy-row" }, name, go)));
  name.focus();
  const submit = async () => {
    go.disabled = true;
    const invite = await act(api("POST", "/api/agent-access/invites", { name_hint: name.value.trim() }));
    go.disabled = false;
    if (!invite) return;
    const until = new Date(invite.expires_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const text = h("textarea", { class: "invite-text", id: "invite-instructions", readonly: true });
    text.value = invite.instructions;
    area.replaceChildren(h("div", { class: "field" },
      h("div", { class: "label" }, "Paste this into your agent"),
      h("p", { class: "muted" }, `It holds a one-time code that works once, until ${until}. The agent joins with it and gets its own key to this list.`),
      text,
      h("div", { class: "copy-row end" }, copyButton(invite.instructions)),
    ));
  };
  go.addEventListener("click", submit);
  name.addEventListener("keydown", (event) => { if (event.key === "Enter") submit(); });
}

function closeOverlay(id) {
  document.getElementById(id).classList.remove("show");
}

for (const id of ["settings", "voice-note", "note-original", "projects"]) {
  const overlay = document.getElementById(id);
  overlay.addEventListener("click", (event) => { if (event.target === overlay) closeOverlay(id); });
}
document.getElementById("appearance").addEventListener("click", (event) => { if (event.target.id === "appearance") closeAppearance(); });
document.getElementById("open-settings").addEventListener("click", () => openSettings());
document.getElementById("board-settings").addEventListener("click", () => { if (board.taskId !== null) openSettings(null, board.taskId); });
document.getElementById("close-settings").addEventListener("click", () => closeOverlay("settings"));
document.getElementById("close-voice-note").addEventListener("click", () => closeOverlay("voice-note"));
document.getElementById("voice-status").addEventListener("click", () => openSettings("voice"));
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.target === searchInput) return;
  if (document.getElementById("menu")) closeMenu();
  else if (board.pickingColorOf !== null) closeNotePalette();
  else if (document.getElementById("voice-note").classList.contains("show")) closeOverlay("voice-note");
  // The Appearance window sits over the projects page: Escape closes it alone, and the page stays.
  else if (state.appearanceOf !== null) closeAppearance();
  else { closeOverlay("settings"); closeOverlay("note-original"); closeOverlay("projects"); }
});

// -- adding -----------------------------------------------------------------

const ADD_PLACEHOLDER = { task: "Add a task, or “add eggs to the shopping list”", list: "Name a new list, such as “Packing for Yellowstone”" };

function setAddKind(kind) {
  state.addKind = kind;
  for (const button of document.querySelectorAll("#add-form .kind button")) {
    const isOn = button.dataset.kind === kind;
    button.classList.toggle("on", isOn);
    button.setAttribute("aria-pressed", String(isOn));
  }
  const input = document.getElementById("add-input");
  input.placeholder = ADD_PLACEHOLDER[kind];
  input.focus();
}

for (const button of document.querySelectorAll("#add-form .kind button")) {
  button.addEventListener("click", () => setAddKind(button.dataset.kind));
}

// What the add box reads as when the task is for, shown beside the words as they are typed ("Tomorrow at 5:00 PM");
// its × keeps the words as typed instead, until the box is emptied.
const addWhen = document.getElementById("add-when");
let addWhenTimer = null;
let addWhenSequence = 0;

function hideAddWhen() {
  addWhenSequence += 1;
  state.addWhen = null;
  addWhen.hidden = true;
  addWhen.replaceChildren();
}

async function readAddWhen() {
  const input = document.getElementById("add-input");
  const text = input.value.trim();
  if (!text || state.addKeepWords) {
    hideAddWhen();
    return;
  }
  const sequence = ++addWhenSequence;
  const read = await api("GET", `/api/when?text=${encodeURIComponent(text)}`).catch(() => null);
  if (sequence !== addWhenSequence) return;
  if (!read || !read.due_date) {
    hideAddWhen();
    return;
  }
  state.addWhen = read;
  const said = read.described[0].toUpperCase() + read.described.slice(1);
  addWhen.replaceChildren(
    h("span", { class: "due-icon", html: read.due_time ? BELL_SVG : CLOCK_SVG }),
    h("span", { class: "add-when-text" }, said),
    h("button", {
      type: "button", class: "add-when-keep", id: "add-when-keep", "data-part": OWN_PART,
      title: `Keep “${read.words}” in the title instead`, "aria-label": `Keep “${read.words}” in the title instead`,
      onclick: (event) => {
        event.stopPropagation();
        state.addKeepWords = true;
        hideAddWhen();
        input.focus();
      },
    }, "×"),
  );
  addWhen.title = `Read from “${read.words}”, which comes off the title${read.due_time ? "; you are reminded on your phone then" : ""}.`;
  addWhen.hidden = false;
}

document.getElementById("add-input").addEventListener("input", (event) => {
  clearTimeout(addWhenTimer);
  if (!event.target.value.trim()) {
    state.addKeepWords = false;
    hideAddWhen();
    return;
  }
  addWhenTimer = setTimeout(readAddWhen, 150);
});

let toastTimer = null;
// How long a note stays up: one with something to press long enough to press it; a plain one only to be read.
const TOAST_SHOWN_MS = 8000;
const PROJECT_NOTE_SHOWN_MS = 2000;
// Matches the fade in app.css (.toast.fading).
const TOAST_FADE_MS = 300;

function showToast(message, onUndo, actionLabel = "Undo", shownMs = TOAST_SHOWN_MS) {
  const toast = document.getElementById("toast");
  const undo = onUndo ? h("button", { id: "toast-undo", onclick: async () => { toast.hidden = true; await onUndo(); } }, actionLabel) : null;
  toast.replaceChildren(...[h("span", {}, message), undo].filter(Boolean));
  toast.classList.remove("fading");
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.classList.add("fading");
    toastTimer = setTimeout(() => { toast.hidden = true; toast.classList.remove("fading"); }, TOAST_FADE_MS);
  }, shownMs);
}

// -- talking from mlem's Mac app: a mic in the add row has mlem's voice helper on that Mac listen (as its shortcut
// does); what is said goes in the project picked beside the box, unless it names another. The app passes the click on
// to the helper (window.mlemMac.listen) and what the helper is doing back to the page (window.mlemVoiceState).

const VOICE_BUSY_STATES = new Set(["starting", "loading", "transcribing", "sending"]);
// How long the helper has to answer a click before the page says it is not running.
const VOICE_ANSWER_MS = 2500;
// A problem the helper reports this long after a click is shown; one at any other time is its own business.
const VOICE_PROBLEM_SHOWN_MS = 120 * 1000;
const voice = { unanswered: null, askedAt: 0, pause: null };

function setUpVoiceButton() {
  if (!IN_MAC_APP || typeof window.mlemMac.listen !== "function") return;
  const button = h("button", {
    type: "button", class: "voice-btn", id: "add-voice", html: MIC_SVG, "aria-pressed": "false",
    "aria-label": "Say what to add", title: "Say what to add: mlem on this Mac listens (click again to stop)",
    onclick: askToListen,
  });
  document.getElementById("add-field").before(button);
  window.mlemVoiceState = showVoiceState;
  window.mlemMac.askVoiceState?.();
}

function askToListen() {
  const button = document.getElementById("add-voice");
  clearTimeout(voice.unanswered);
  voice.askedAt = Date.now();
  button.classList.add("asking");
  voice.unanswered = setTimeout(() => {
    voice.unanswered = null;
    button.className = "voice-btn";
    showToast("mlem's voice helper is not running on this Mac. Start it from mlem.app in your mlem folder (the microphone in the menu bar), then try again.");
  }, VOICE_ANSWER_MS);
  window.mlemMac.listen(state.addProjectId ?? state.projectId);
}

// What the voice helper is doing now: listening (the mic goes red; a click stops it), busy with what was said, or ready;
// and how long a pause ends what is said, which Settings show.
function showVoiceState({ state: doing, text, pause }) {
  clearTimeout(voice.unanswered);
  voice.unanswered = null;
  if (typeof pause === "number" && pause > 0) {
    voice.pause = pause;
    showPauseSetting();
  }
  const button = document.getElementById("add-voice");
  if (!button) return;
  const isListening = doing === "listening";
  button.className = "voice-btn" + (isListening ? " listening" : VOICE_BUSY_STATES.has(doing) ? " busy" : "");
  button.setAttribute("aria-pressed", String(isListening));
  button.title = isListening ? "Listening: click to stop" : VOICE_BUSY_STATES.has(doing) && text ? text : "Say what to add: mlem on this Mac listens (click again to stop)";
  if (doing === "problem" && text && Date.now() - voice.askedAt < VOICE_PROBLEM_SHOWN_MS) showToast(text);
}

document.getElementById("add-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = document.getElementById("add-input");
  const text = input.value.trim();
  if (!text) return;
  const projectId = projectById(state.addProjectId)?.id ?? state.projectId;
  const added = await act(api("POST", "/api/quick-add", { text, kind: state.addKind, project_id: projectId, keep_words: state.addKeepWords }));
  if (!added) return;
  input.value = "";
  state.addKeepWords = false;
  hideAddWhen();
  if (projectId !== state.projectId) {
    // Added to another project: it is not on this list, so the page says where it went and offers to go there.
    const made = added.task || added.added_to;
    const target = projectById(projectId);
    const what = added.added_to ? added.items.map((item) => `“${item.title}”`).join(", ") : `“${made.title}”`;
    showToast(`Added ${what} to ${target?.name || "another project"}`, async () => {
      await setProject(projectId);
      select(made.id);
    }, "Go there");
    if (added.task?.kind === "list") setAddKind("task");
    loadProjects();
    return;
  }
  if (added.added_to) {
    const list = added.added_to;
    const names = added.items.map((item) => `“${item.title}”`).join(", ");
    showToast(added.made_list ? `Made “${list.title}” with ${names}` : `Added ${names} to ${list.title}`, async () => {
      const ids = added.made_list ? [list.id] : added.items.map((item) => item.id);
      for (const id of ids) await act(api("DELETE", `/api/tasks/${id}`));
      refresh();
    });
    state.collapsed.delete(list.status);
    await refresh();
    select(list.id);
    return;
  }
  const task = added.task;
  if (task.kind === "list") {
    state.focusItemBoxOf = task.id;
    setAddKind("task");
  }
  state.collapsed.delete(sectionKeyOf(task));
  await refresh();
  select(task.id);
});

// -- sticky notes -------------------------------------------------------------

// The board is an endless surface the notes sit on, every note the same size. The view says where the board is shown:
// the screen point its origin is at, and the zoom. A dragged note lands on the free spot nearest where it was dropped
// (the rule the app keeps, worked out here too so a dashed outline shows where it will land while it is dragged).
const BOARD_VIEW_KEY = "mlem-board-view";
const ZOOM_MIN = 0.2;
const ZOOM_MAX = 2.5;
const ZOOM_STEP = 1.25;
// The board first opens no smaller than this, so a note's words can be read.
const FIRST_VIEW_MIN_ZOOM = 0.7;
// How far (in screen pixels) a press must move before it drags a note rather than opens it.
const DRAG_THRESHOLD = 4;
// The colours a note can be (the app's list), in the palette's order, and the key the next new note's colour is kept
// under on this device: the last one picked, on either board (the whiteboard keeps it too).
const NOTE_COLORS = ["yellow", "orange", "red", "pink", "purple", "blue", "green", "grey"];
const NEXT_NOTE_COLOR_KEY = "mlem-next-note-color";

function nextNoteColor() {
  const saved = localStorage.getItem(NEXT_NOTE_COLOR_KEY);
  return NOTE_COLORS.includes(saved) ? saved : "yellow";
}

function colorName(color) {
  return color[0].toUpperCase() + color.slice(1);
}

// A board: a project's own (taskId null, the project showing), or a task's (or a list's) own, whose notes and drawing
// are the task's. Each keeps its own notes, view, and whiteboard. `board` is the one showing (or last shown); the
// project's is kept, its whiteboard loaded behind, while a task's shows, and a task's is let go once it is left.
// Switching project puts a fresh board of the new project in the shared board's place.
function newBoard(taskId, projectId = state.projectId) {
  return {
    taskId,
    projectId,
    notes: [],
    size: { width: 200, height: 200, gap: 24 },
    isLoaded: false,
    isStale: true,
    view: null,
    // The element of every note on the board, by id ("draft" for a note being written that is not saved yet).
    elements: new Map(),
    editingId: null,
    draft: null,
    drag: null,
    // The pointers pressed on the bare board (one pans, two pinch), by pointer id.
    pointers: new Map(),
    shortening: new Set(),
    // The note whose original wording is shown, and the one whose palette shows in its foot.
    originalOf: null,
    pickingColorOf: null,
    // tldraw's board once it is mounted (and once it is ready to show: its drawing loaded and its view set), and the
    // element it is mounted in.
    tldraw: null,
    tldrawReady: false,
    tldrawMounting: null,
    tldrawFailed: false,
    host: null,
    isClosed: false,
    // Which draws the notes: the whiteboard, or mlem's own sticky notes ("stickies").
    kind: "stickies",
  };
}

let sharedBoard = newBoard(null, null);
let board = sharedBoard;

// The project showing changed: its board takes the shared board's place (the old one's whiteboard let go), and
// whatever showed is left, as going to another project means.
function switchSharedBoard(projectId) {
  leaveTaskBoard();
  const old = sharedBoard;
  sharedBoard = newBoard(null, projectId);
  sharedBoard.kind = state.view === "whiteboard" ? "whiteboard" : "stickies";
  useBoard(sharedBoard);
  closeBoard(old);
}
// Which board the app offers (GET /api/board/setup), and tldraw's script loading (once), for every board.
const boards = { setup: null, whiteboardLoading: null };

const boardEl = document.getElementById("board");
const worldEl = document.getElementById("board-world");

function noteById(id) {
  return board.notes.find((note) => note.id === id);
}

function overlapsSpot(a, b) {
  return Math.abs(a.x - b.x) < board.size.width + board.size.gap && Math.abs(a.y - b.y) < board.size.height + board.size.gap;
}

// The spot nearest `wanted` that overlaps none of `others` (the same rule the app keeps).
function nearestFreeSpot(wanted, others) {
  const isFree = (spot) => !others.some((other) => overlapsSpot(spot, other));
  if (isFree(wanted)) return wanted;
  const stepX = board.size.width + board.size.gap;
  const stepY = board.size.height + board.size.gap;
  const xs = new Set([wanted.x, ...others.flatMap((other) => [other.x - stepX, other.x + stepX])]);
  const ys = new Set([wanted.y, ...others.flatMap((other) => [other.y - stepY, other.y + stepY])]);
  const spots = [];
  for (const x of xs) for (const y of ys) spots.push({ x, y, d: (x - wanted.x) ** 2 + (y - wanted.y) ** 2 });
  spots.sort((a, b) => a.d - b.d || a.y - b.y || a.x - b.x);
  return spots.find(isFree) || wanted;
}

function otherSpots(leavingOut) {
  return board.notes.filter((note) => note.id !== leavingOut).map((note) => ({ x: note.x, y: note.y }));
}

// -- the view

function boardPoint(clientX, clientY) {
  const rect = boardEl.getBoundingClientRect();
  return { x: (clientX - rect.left - board.view.x) / board.view.zoom, y: (clientY - rect.top - board.view.y) / board.view.zoom };
}

// Each board remembers where it was left on this device (the default project's under the key from before projects).
function boardViewKey(b = board) {
  if (b.taskId !== null) return `${BOARD_VIEW_KEY}-task-${b.taskId}`;
  return projectById(b.projectId)?.is_default === false ? `${BOARD_VIEW_KEY}-project-${b.projectId}` : BOARD_VIEW_KEY;
}

function applyView() {
  const { x, y, zoom } = board.view;
  worldEl.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
  document.getElementById("zoom-level").textContent = `${Math.round(zoom * 100)}%`;
  localStorage.setItem(boardViewKey(), JSON.stringify(board.view));
}

// Zoom by `factor` keeping the board point under the screen point (relative to the board) where it is.
function zoomAt(screenX, screenY, factor) {
  const zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, board.view.zoom * factor));
  const scale = zoom / board.view.zoom;
  board.view = { x: screenX - (screenX - board.view.x) * scale, y: screenY - (screenY - board.view.y) * scale, zoom };
  applyView();
}

function zoomAtCentre(factor) {
  zoomAt(boardEl.clientWidth / 2, boardEl.clientHeight / 2, factor);
}

// Fit every note in view, at most at 100%. With `minZoom`, never smaller than that: the notes' top-left corner is
// then what shows, so a phone opens on notes it can read rather than a far view of every one.
function fitBoard(minZoom = ZOOM_MIN) {
  const width = boardEl.clientWidth;
  const height = boardEl.clientHeight;
  if (!board.notes.length) {
    board.view = { x: 40, y: 40, zoom: 1 };
    applyView();
    return;
  }
  const left = Math.min(...board.notes.map((note) => note.x));
  const top = Math.min(...board.notes.map((note) => note.y));
  const right = Math.max(...board.notes.map((note) => note.x)) + board.size.width;
  const bottom = Math.max(...board.notes.map((note) => note.y)) + board.size.height;
  const margin = 40;
  // Room at the bottom for the zoom buttons.
  const fit = Math.min((width - 2 * margin) / (right - left), (height - 2 * margin - 50) / (bottom - top));
  const zoom = Math.min(1, Math.max(minZoom, fit));
  if (zoom > fit) {
    const edge = Math.min(margin, 20);
    board.view = { x: edge - left * zoom, y: edge - top * zoom, zoom };
  } else {
    board.view = {
      x: (width - (right - left) * zoom) / 2 - left * zoom,
      y: Math.max(margin, (height - 50 - (bottom - top) * zoom) / 2) - top * zoom,
      zoom,
    };
  }
  applyView();
}

// -- drawing the notes

function placeNote(el, x, y) {
  el.style.left = `${x}px`;
  el.style.top = `${y}px`;
  el.style.width = `${board.size.width}px`;
  el.style.height = `${board.size.height}px`;
}

function noteSourceText(note) {
  if (note.source === "voice") return "Said";
  if (note.source === "agent") return note.added_by;
  if (note.added_by.startsWith("Menu bar")) return "Menu bar";
  return "";
}

function newNoteElement(id) {
  const el = h("div", { class: "sticky", "data-id": String(id) });
  el.addEventListener("pointerdown", (event) => onNotePointerDown(event, el));
  el.addEventListener("pointermove", (event) => onNotePointerMove(event, el));
  el.addEventListener("pointerup", (event) => onNotePointerUp(event, el));
  el.addEventListener("pointercancel", (event) => onNotePointerUp(event, el, true));
  board.elements.set(id, el);
  worldEl.append(el);
  return el;
}

function fillNote(el, note) {
  const isShortening = board.shortening.has(note.id);
  const isPicking = board.pickingColorOf === note.id;
  const signature = [note.text, note.original_text !== null, note.x, note.y, note.created_at, isShortening, note.color, isPicking].join("\u0000");
  if (el.dataset.signature === signature) return;
  el.dataset.signature = signature;
  el.dataset.noteColor = note.color;
  placeNote(el, note.x, note.y);
  if (isPicking) {
    el.replaceChildren(
      h("div", { class: "sticky-text" }, note.text),
      h(
        "div",
        { class: "sticky-foot sticky-palette", role: "group", "aria-label": "Note color" },
        NOTE_COLORS.map((color) => h("button", {
          class: "sticky-swatch",
          "data-note-color": color,
          title: colorName(color),
          "aria-label": colorName(color),
          "aria-pressed": String(color === note.color),
          onclick: () => setNoteColor(note.id, color),
        })),
      ),
    );
    return;
  }
  const source = noteSourceText(note);
  const when = formatTime(note.created_at);
  const meta = h("span", { class: "sticky-meta", title: `Added by ${note.added_by}, ${when}` });
  if (note.voice_note_id) {
    meta.append(h("button", { class: "sticky-link", title: "The voice note it came from", onclick: () => openVoiceNote(note.voice_note_id) }, source), ` · ${when}`);
  } else {
    meta.append(source ? `${source} · ${when}` : when);
  }
  el.replaceChildren(
    h("div", { class: "sticky-text" }, note.text),
    h(
      "div",
      { class: "sticky-foot" },
      meta,
      note.original_text !== null
        ? h("button", { class: "sticky-act", title: "What the note said before Claude shortened it", onclick: () => openOriginal(note.id) }, "Original")
        : null,
      h(
        "button",
        {
          class: `sticky-act sticky-shorten${isShortening ? " busy" : ""}`,
          title: "Have Claude shorten this note so it fits",
          disabled: isShortening,
          onclick: () => shortenNote(note.id),
        },
        isShortening ? "Shortening…" : "Shorten",
      ),
      h("button", { class: "sticky-swatch sticky-color", title: "Note color", "aria-label": "Note color", onclick: () => openNotePalette(note.id) }),
      h("button", {
        class: "sticky-copy-link", html: LINK_SVG, title: "Copy this note's link: it opens the board with the note picked out",
        "aria-label": "Copy this note's link", onclick: () => copyLink(linkTo("note", note.id, note.link), "the note"),
      }),
      h("button", { class: "sticky-x", title: "Delete this note", "aria-label": "Delete this note", onclick: () => deleteNote(note.id) }, "×"),
    ),
  );
}

// A note whose words run past its bottom edge is long: it fades out there and offers to be shortened.
function markLongNotes() {
  requestAnimationFrame(() => {
    for (const [id, el] of board.elements) {
      if (id === "draft" || id === board.editingId) continue;
      const text = el.querySelector(".sticky-text");
      if (text) el.classList.toggle("long", text.scrollHeight > text.clientHeight + 2);
    }
  });
}

// Both boards follow the notes: the whiteboard is kept up to date behind mlem's own, so a switch shows it at once.
function renderBoard() {
  if (board.tldraw) board.tldraw.setNotes(board.notes, [...board.shortening]);
  if (wantsWhiteboard()) return;
  showNotePalette();
  const ids = new Set(board.notes.map((note) => note.id));
  for (const [id, el] of board.elements) {
    if (id !== "draft" && !ids.has(id) && id !== board.editingId) {
      el.remove();
      board.elements.delete(id);
    }
  }
  for (const note of board.notes) {
    const el = board.elements.get(note.id) || newNoteElement(note.id);
    // A note being dragged or written in is left as it is until that ends.
    if (board.drag?.id === note.id || board.editingId === note.id) continue;
    fillNote(el, note);
  }
  const empty = document.getElementById("board-empty");
  empty.hidden = board.notes.length > 0 || board.draft !== null;
  empty.textContent = board.taskId === null
    ? "No sticky notes yet. Add one, double-click the board, or say “sticky note” in a voice note."
    : "No sticky notes on this board yet. Add one, or double-click the board.";
  markLongNotes();
}

function notesPath(b = board) {
  if (b.taskId !== null) return `/api/notes?task=${b.taskId}`;
  return b.projectId === null ? "/api/notes" : `/api/notes?project=${b.projectId}`;
}

// What a new note on a board is posted with, to land on that board.
function boardOf(b = board) {
  return { task_id: b.taskId, project_id: b.taskId === null ? b.projectId : null };
}

async function loadNotes() {
  const b = board;
  const data = await api("GET", notesPath(b));
  b.notes = data.notes;
  b.size = { width: data.note_width, height: data.note_height, gap: data.gap };
  b.isLoaded = true;
  b.isStale = false;
  if (b === board) renderBoard();
}

async function showBoard() {
  // Neither board until the app says which it offers, so the one does not flash up before the other.
  if (!boards.setup) {
    boardEl.classList.add("loading");
    await act(loadBoardSetup());
  }
  showWhichBoard();
  const wasStale = board.isStale;
  if (board.isStale) await act(loadNotes());
  if (board.tldraw && wasStale) act(board.tldraw.refreshDrawing());
  if (wantsWhiteboard()) {
    await mountTldraw(boards.setup);
    showWhichBoard();
    return;
  }
  // mlem's own board, drawn before it is uncovered so no note slides from where it was to where it is now.
  if (!board.view) {
    const saved = JSON.parse(localStorage.getItem(boardViewKey()) || "null");
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y) && Number.isFinite(saved.zoom)) {
      board.view = saved;
      applyView();
    } else {
      fitBoard(FIRST_VIEW_MIN_ZOOM);
    }
  }
  renderBoard();
  showWhichBoard();
  markLongNotes();
  // The whiteboard is loaded behind it meanwhile, so a switch to it (or a click on a note) shows it at once.
  if (boards.setup?.kind === "tldraw" && offersWhiteboard()) mountTldraw(boards.setup);
}

// -- tldraw's board

// When the app offers tldraw's whiteboard (a tldraw licence key is saved, or the app runs tldraw's development build),
// the notes are drawn on it, and it also draws, ties notes together with arrows, and holds shapes and pictures. Its
// script (built from frontend/) is loaded the first time a board shows, and mounted in place of mlem's own board.
// The tabs at the top go between the shared board's two: Stickies (mlem's own board, the notes on their own) and
// Whiteboard. A task's own board has the switch at its top when it offers both.
async function loadBoardSetup() {
  boards.setup ??= await api("GET", "/api/board/setup");
  document.getElementById("tab-whiteboard").hidden = boards.setup.kind !== "tldraw";
  return boards.setup;
}

function wantsWhiteboard() {
  return boards.setup?.kind === "tldraw" && board.kind === "whiteboard" && !board.tldrawFailed && offersWhiteboard();
}

function taskById(id) {
  return state.tasks.find((task) => task.id === id);
}

// What a board offers: the shared one, both; a task's, what the owner gave it.
function offersWhiteboard(b = board) {
  return b.taskId === null || ["whiteboard", "both"].includes(taskById(b.taskId)?.board);
}

function isBoardShown() {
  return state.view !== "tasks" || state.taskBoard !== null;
}

function isOnWhiteboard() {
  return boardEl.classList.contains("tldraw");
}

// Show the board picked: the whiteboard once it is ready (until then, neither), else mlem's own.
function showWhichBoard() {
  const isWhiteboard = wantsWhiteboard();
  boardEl.classList.toggle("tldraw", isWhiteboard);
  boardEl.classList.toggle("loading", !boards.setup || (isWhiteboard && !board.tldrawReady));
  if (board.tldraw && board.tldrawReady) board.tldraw.setShown(isWhiteboard && isBoardShown());
  showBoardHead();
}

function nextFrame() {
  return new Promise((resolve) => requestAnimationFrame(() => resolve()));
}

// A task's own board says whose it is, with the way back to the task, and the switch between its two when it has both.
function showBoardHead() {
  const head = document.getElementById("board-head");
  const task = board.taskId !== null ? taskById(board.taskId) : undefined;
  head.hidden = !task || state.taskBoard === null;
  if (head.hidden) return;
  document.getElementById("board-title").textContent = task.title;
  const switchEl = document.getElementById("board-switch");
  switchEl.hidden = !(task.board === "both" && boards.setup?.kind === "tldraw");
  const shown = wantsWhiteboard() ? "whiteboard" : "stickies";
  for (const button of switchEl.querySelectorAll("[data-board]")) {
    button.setAttribute("aria-pressed", String(button.dataset.board === shown));
  }
}

// The two kinds show the same stretch of the board: a switch keeps every note where it was on screen. The one put
// away stays loaded behind the other.
async function setBoardKind(kind) {
  // A press on Whiteboard after it failed to load tries it again.
  if (kind === board.kind && !board.tldrawFailed) return showBoard();
  const camera = board.tldrawReady ? board.tldraw.camera() : null;
  if (kind === "stickies" && camera && isOnWhiteboard()) {
    const zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, camera.z));
    board.view = { x: camera.x * camera.z, y: camera.y * camera.z, zoom };
    applyView();
  }
  if (kind === "whiteboard" && camera && board.view && !isOnWhiteboard()) {
    board.tldraw.setCamera({ x: board.view.x / board.view.zoom, y: board.view.y / board.view.zoom, z: board.view.zoom });
    // The whiteboard draws its new view on its next frame: it is uncovered after that, not before.
    await nextFrame();
    await nextFrame();
  }
  board.kind = kind;
  board.tldrawFailed = false;
  if (board.taskId !== null) markTabs(kind === "whiteboard" ? "whiteboard" : "notes");
  await showBoard();
}

// A note opened to write in from mlem's own board: on the board's whiteboard when it has one that shows the notes
// (the shared board goes to its Whiteboard tab), else in place.
async function openNote(id) {
  const isOnBoth = boards.setup?.kind === "tldraw" && offersWhiteboard() && notesShownOn(board);
  if (!isOnBoth) {
    startEditing(id);
    return;
  }
  await act(board.taskId === null ? setView("whiteboard") : setBoardKind("whiteboard"));
  if (board.tldrawReady && isOnWhiteboard()) board.tldraw.editNote(id);
  else startEditing(id);
}

for (const button of document.querySelectorAll("#board-switch [data-board]")) {
  button.addEventListener("click", () => setBoardKind(button.dataset.board));
}

function loadWhiteboard(setup) {
  boards.whiteboardLoading ??= Promise.all([loadStylesheet(setup.stylesheet), import(setup.script)]).catch((error) => {
    boards.whiteboardLoading = null;
    throw error;
  });
  return boards.whiteboardLoading;
}

function loadStylesheet(href) {
  return new Promise((resolve, reject) => {
    const link = h("link", { rel: "stylesheet", href });
    link.addEventListener("load", resolve);
    link.addEventListener("error", () => reject(new Error(`Could not load ${href}`)));
    document.head.append(link);
  });
}

// Mounted once for its board, and kept while that board is: the switch only uncovers it or puts it behind mlem's own.
function mountTldraw(setup) {
  const b = board;
  if (b.tldrawReady || b.tldrawFailed) return Promise.resolve();
  b.tldrawMounting ??= mountTldrawOnce(setup, b).finally(() => {
    b.tldrawMounting = null;
  });
  return b.tldrawMounting;
}

async function mountTldrawOnce(setup, b) {
  try {
    await loadWhiteboard(setup);
    if (b.tldraw || b.isClosed) return;
    b.host = h("div", { class: "mlem-tldraw" + (b === board ? "" : " parked") });
    boardEl.append(b.host);
    const view = b.view;
    b.tldraw = window.mlemTldrawBoard.mount(b.host, {
      licenseKey: setup.license_key,
      size: b.size,
      taskId: b.taskId,
      projectId: b.projectId,
      // Where mlem's own board was, if it has shown.
      view: view ? { x: view.x / view.zoom, y: view.y / view.zoom, z: view.zoom } : null,
      hooks: {
        api,
        formatTime,
        openVoiceNote,
        openOriginal,
        shortenNote,
        showError: showBanner,
        noteSaved(note) {
          const known = b.notes.find((other) => other.id === note.id);
          if (known) Object.assign(known, note);
          else b.notes.push(note);
        },
        noteDeleted(id) {
          b.notes = b.notes.filter((note) => note.id !== id);
        },
        // A task's badge on the whiteboard (on what the task was made from) opens the task.
        openTask(task) {
          goToHit({ kind: task.kind === "list" ? "list" : "task", id: task.id, project_id: task.project_id, status: task.status });
        },
        // The link button on a piece or concept in the Pieces list, on a project's board (a task's own has none).
        ...(b.taskId === null && b.projectId !== null
          ? { copyLink: (thing) => copyLink(whiteboardLink(b.projectId, thing.id), `“${thing.name}”`) }
          : {}),
      },
    });
    b.tldraw.setNotesShown(notesShownOn(b));
    b.tldraw.setNotes(b.notes, [...b.shortening]);
    await b.tldraw.ready;
    // Where mlem's own board is now, if it has shown (the owner may have moved it while the whiteboard loaded), drawn
    // before the whiteboard is uncovered.
    if (b.view) {
      b.tldraw.setCamera({ x: b.view.x / b.view.zoom, y: b.view.y / b.view.zoom, z: b.view.zoom });
      await nextFrame();
      await nextFrame();
    }
    b.tldrawReady = true;
    // Left while it loaded.
    if (b.isClosed) closeBoard(b);
  } catch (error) {
    // mlem's own board, then.
    const wasWanted = b === board && wantsWhiteboard();
    b.tldrawFailed = true;
    b.tldraw?.unmount();
    b.tldraw = null;
    b.host?.remove();
    b.host = null;
    if (wasWanted) showBanner(`Could not load tldraw's board: ${error.message}`);
    if (b === board && isBoardShown()) showBoard();
  } finally {
    if (b === board) showWhichBoard();
  }
}

// -- writing on a note

// Turn a note (or the draft) into a box to write in; it saves when the box loses the focus.
function startEditing(id) {
  const el = board.elements.get(id);
  const note = id === "draft" ? null : noteById(id);
  if (!el) return;
  board.editingId = id;
  el.classList.add("editing");
  el.classList.remove("long");
  const box = h("textarea", { class: "sticky-box", "data-part": OWN_PART, maxlength: "5000", "aria-label": "What the note says" });
  box.value = note ? note.text : "";
  let isDone = false;
  const finish = (save) => {
    if (isDone) return;
    isDone = true;
    finishEditing(id, save ? box.value.trim() : null);
  };
  box.addEventListener("blur", () => finish(true));
  box.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); finish(true); }
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); finish(true); }
  });
  box.addEventListener("pointerdown", (event) => event.stopPropagation());
  const text = el.querySelector(".sticky-text");
  if (text) text.replaceWith(box);
  else el.prepend(box);
  box.focus();
  box.setSelectionRange(box.value.length, box.value.length);
}

async function finishEditing(id, text) {
  // Kept on the board it was written on, should the page go to another meanwhile.
  const b = board;
  const redraw = () => { if (b === board) renderBoard(); };
  const el = b.elements.get(id);
  b.editingId = null;
  if (el) el.classList.remove("editing");
  if (id === "draft") {
    const spot = b.draft;
    const color = el?.dataset.noteColor || nextNoteColor();
    b.draft = null;
    b.elements.delete("draft");
    if (!text) {
      if (el) el.remove();
      redraw();
      return;
    }
    // The note stays as written while it is saved, and gives way to the saved note in the same frame: it never blinks
    // out meanwhile. It is kept out of the board's elements, so nothing redrawn meanwhile takes it away early.
    if (el) {
      el.classList.remove("draft");
      el.querySelector(".sticky-box")?.replaceWith(h("div", { class: "sticky-text" }, text));
    }
    const added = await act(api("POST", "/api/notes", { text, x: spot.x, y: spot.y, ...boardOf(b), color }));
    if (added && !b.notes.some((other) => other.id === added.id)) b.notes.push(added);
    redraw();
    if (el) el.remove();
    return;
  }
  const note = b.notes.find((other) => other.id === id);
  if (el) delete el.dataset.signature;
  if (note && text && text !== note.text) {
    note.text = text;
    redraw();
    const saved = await act(api("PATCH", `/api/notes/${id}`, { text }));
    if (saved) Object.assign(note, saved);
  }
  redraw();
}

// A new note to write, on the free spot nearest the board point given (its centre).
function startDraft(centre) {
  if (board.editingId !== null) return;
  const wanted = { x: Math.round(centre.x - board.size.width / 2), y: Math.round(centre.y - board.size.height / 2) };
  board.draft = nearestFreeSpot(wanted, otherSpots(null));
  const el = h("div", { class: "sticky draft", "data-note-color": nextNoteColor() });
  el.append(h("div", { class: "sticky-foot" }, h("span", { class: "sticky-meta" }, "New note")));
  placeNote(el, board.draft.x, board.draft.y);
  board.elements.set("draft", el);
  worldEl.append(el);
  document.getElementById("board-empty").hidden = true;
  startEditing("draft");
}

function addNoteInView() {
  const rect = boardEl.getBoundingClientRect();
  startDraft(boardPoint(rect.left + rect.width / 2, rect.top + rect.height / 2 - 25));
}

// -- moving a note

function onNotePointerDown(event, el) {
  const id = Number(el.dataset.id);
  if (event.button !== 0 || !id || board.editingId === id || event.target.closest("button")) return;
  event.stopPropagation();
  const note = noteById(id);
  if (!note) return;
  el.setPointerCapture(event.pointerId);
  board.drag = { id, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, origin: { x: note.x, y: note.y }, isMoving: false, at: null, landing: null };
}

function onNotePointerMove(event, el) {
  const drag = board.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  const dx = event.clientX - drag.startX;
  const dy = event.clientY - drag.startY;
  if (!drag.isMoving) {
    if (Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
    drag.isMoving = true;
    el.classList.add("dragging");
    drag.landing = h("div", { class: "landing" });
    worldEl.prepend(drag.landing);
  }
  drag.at = { x: Math.round(drag.origin.x + dx / board.view.zoom), y: Math.round(drag.origin.y + dy / board.view.zoom) };
  placeNote(el, drag.at.x, drag.at.y);
  const landing = nearestFreeSpot(drag.at, otherSpots(drag.id));
  placeNote(drag.landing, landing.x, landing.y);
}

async function onNotePointerUp(event, el, isCancelled = false) {
  const drag = board.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  board.drag = null;
  el.classList.remove("dragging");
  if (drag.landing) drag.landing.remove();
  const note = noteById(drag.id);
  if (!note) return;
  if (!drag.isMoving) {
    if (!isCancelled) openNote(drag.id);
    return;
  }
  if (isCancelled || !drag.at) {
    delete el.dataset.signature;
    renderBoard();
    return;
  }
  // Land it where it will end up at once; the app's answer has the last word.
  const landing = nearestFreeSpot(drag.at, otherSpots(drag.id));
  Object.assign(note, landing);
  delete el.dataset.signature;
  renderBoard();
  const moved = await act(api("PATCH", `/api/notes/${drag.id}`, { x: drag.at.x, y: drag.at.y }));
  if (moved) Object.assign(note, moved);
  renderBoard();
}

// -- panning and zooming the board

// As on the whiteboard: the right button (or the middle one) moves the board from anywhere on it, notes included,
// and the left one moves only notes. A finger (or pen) has one button: it moves the board from the bare board.
boardEl.addEventListener("pointerdown", (event) => {
  if (isOnWhiteboard() || event.target.closest(".board-tools, .board-head, .note-palette")) return;
  const isMovingButton = event.button === 2 || event.button === 1;
  if (event.pointerType === "mouse" ? !isMovingButton : event.target.closest(".sticky") && !isMovingButton) return;
  if (event.button === 1) event.preventDefault();
  board.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  boardEl.setPointerCapture(event.pointerId);
  boardEl.classList.add("panning");
});

boardEl.addEventListener("pointermove", (event) => {
  const last = board.pointers.get(event.pointerId);
  if (!last || !board.view) return;
  const rect = boardEl.getBoundingClientRect();
  if (board.pointers.size === 1) {
    board.view = { ...board.view, x: board.view.x + event.clientX - last.x, y: board.view.y + event.clientY - last.y };
    board.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    applyView();
    return;
  }
  // Two fingers: zoom by how much they spread, about the point between them, and pan as that point moves.
  const [other] = [...board.pointers.entries()].filter(([id]) => id !== event.pointerId).map(([, point]) => point);
  const before = Math.hypot(last.x - other.x, last.y - other.y);
  const after = Math.hypot(event.clientX - other.x, event.clientY - other.y);
  board.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  const middleBefore = { x: (last.x + other.x) / 2 - rect.left, y: (last.y + other.y) / 2 - rect.top };
  const middleAfter = { x: (event.clientX + other.x) / 2 - rect.left, y: (event.clientY + other.y) / 2 - rect.top };
  board.view = { ...board.view, x: board.view.x + middleAfter.x - middleBefore.x, y: board.view.y + middleAfter.y - middleBefore.y };
  if (before > 0) zoomAt(middleAfter.x, middleAfter.y, after / before);
  else applyView();
});

// So a right-click on mlem's own board opens no menu (the workspace's stands aside for one marked handled), as none
// opens over the whiteboard's surface but its own.
boardEl.addEventListener("contextmenu", (event) => {
  if (isOnWhiteboard() || event.target.closest(".board-tools, .board-head, .note-palette")) return;
  event.preventDefault();
});

function endPan(event) {
  board.pointers.delete(event.pointerId);
  if (!board.pointers.size) boardEl.classList.remove("panning");
}
boardEl.addEventListener("pointerup", endPan);
boardEl.addEventListener("pointercancel", endPan);

// A trackpad's pinch (and Ctrl with the wheel) zooms; scrolling pans.
boardEl.addEventListener("wheel", (event) => {
  if (isOnWhiteboard() || !board.view || event.target.closest(".sticky.editing")) return;
  event.preventDefault();
  const rect = boardEl.getBoundingClientRect();
  const unit = event.deltaMode === 1 ? 16 : 1;
  if (event.ctrlKey || event.metaKey) {
    zoomAt(event.clientX - rect.left, event.clientY - rect.top, Math.exp(-event.deltaY * unit * 0.01));
  } else {
    board.view = { ...board.view, x: board.view.x - event.deltaX * unit, y: board.view.y - event.deltaY * unit };
    applyView();
  }
}, { passive: false });

boardEl.addEventListener("dblclick", (event) => {
  if (isOnWhiteboard() || event.target.closest(".sticky, .board-tools, .board-head, .note-palette")) return;
  startDraft(boardPoint(event.clientX, event.clientY));
});

document.getElementById("note-add").addEventListener("click", addNoteInView);
document.getElementById("zoom-in").addEventListener("click", () => zoomAtCentre(ZOOM_STEP));
document.getElementById("zoom-out").addEventListener("click", () => zoomAtCentre(1 / ZOOM_STEP));
document.getElementById("zoom-level").addEventListener("click", () => zoomAtCentre(1 / board.view.zoom));

// Show the project's board with one note in the middle of it, at 100% or the zoom it is at, if closer.
async function showNoteOnBoard(id) {
  await setView(state.view === "whiteboard" && state.settings.notes_on_whiteboard ? "whiteboard" : "notes");
  if (!noteById(id)) await act(loadNotes());
  revealNote(id);
}

// Put one note of the board showing in the middle of the view.
function revealNote(id) {
  if (board.tldraw && isOnWhiteboard()) {
    board.tldraw.showNote(id);
    return;
  }
  const note = noteById(id);
  if (!note || !board.view) return;
  const zoom = Math.max(1, board.view.zoom);
  board.view = {
    x: boardEl.clientWidth / 2 - (note.x + board.size.width / 2) * zoom,
    y: (boardEl.clientHeight - 50) / 2 - (note.y + board.size.height / 2) * zoom,
    zoom,
  };
  applyView();
}

// -- shortening, the original wording, deleting

async function shortenNote(id) {
  if (board.shortening.has(id)) return;
  board.shortening.add(id);
  renderBoard();
  const shortened = await act(api("POST", `/api/notes/${id}/shorten`));
  board.shortening.delete(id);
  const note = noteById(id);
  if (shortened && note) Object.assign(note, shortened);
  renderBoard();
}

function openOriginal(id) {
  const note = noteById(id);
  if (!note || note.original_text === null) return;
  board.originalOf = id;
  document.getElementById("note-original-text").textContent = note.original_text;
  document.getElementById("note-original").classList.add("show");
}

document.getElementById("restore-note").addEventListener("click", async () => {
  const id = board.originalOf;
  closeOverlay("note-original");
  const restored = await act(api("PATCH", `/api/notes/${id}`, { restore_original: true }));
  const note = noteById(id);
  if (restored && note) Object.assign(note, restored);
  renderBoard();
});
document.getElementById("close-note-original").addEventListener("click", () => closeOverlay("note-original"));

// -- a note's colour

// The palette in the note's foot, in place of what is there; a press anywhere else (or Escape) puts the foot back.
function openNotePalette(id) {
  board.pickingColorOf = id;
  renderBoard();
}

function closeNotePalette() {
  if (board.pickingColorOf === null) return;
  board.pickingColorOf = null;
  renderBoard();
}

document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest?.(".sticky-palette")) closeNotePalette();
}, true);

// The colour picked is also the next new note's, on this device.
// The palette always open on the board's left edge rings the colour new notes take; a pick there is also the colour
// of the note being written, if one is. It keeps the keyboard in that note.
const notePaletteEl = document.getElementById("note-palette");
notePaletteEl.append(...NOTE_COLORS.map((color) => h("button", {
  class: "sticky-swatch",
  "data-note-color": color,
  title: colorName(color),
  "aria-label": colorName(color),
  "aria-pressed": "false",
  onclick: () => pickNextNoteColor(color),
})));
for (const type of ["pointerdown", "mousedown"]) notePaletteEl.addEventListener(type, (event) => event.preventDefault());

function showNotePalette() {
  const chosen = nextNoteColor();
  for (const button of notePaletteEl.children) button.setAttribute("aria-pressed", String(button.dataset.noteColor === chosen));
}

function pickNextNoteColor(color) {
  localStorage.setItem(NEXT_NOTE_COLOR_KEY, color);
  const id = board.editingId;
  const el = id === null ? null : board.elements.get(id);
  if (el) el.dataset.noteColor = color;
  if (id !== null && id !== "draft") setNoteColor(id, color);
  showNotePalette();
}

async function setNoteColor(id, color) {
  const b = board;
  b.pickingColorOf = null;
  localStorage.setItem(NEXT_NOTE_COLOR_KEY, color);
  const note = noteById(id);
  if (!note || note.color === color) {
    renderBoard();
    return;
  }
  const was = note.color;
  note.color = color;
  renderBoard();
  const saved = await act(api("PATCH", `/api/notes/${id}`, { color }));
  if (saved) Object.assign(note, saved);
  else note.color = was;
  if (b === board) renderBoard();
}

async function deleteNote(id) {
  const note = noteById(id);
  if (!note) return;
  const deleted = await act(api("DELETE", `/api/notes/${id}`));
  if (!deleted) return;
  board.notes = board.notes.filter((other) => other.id !== id);
  renderBoard();
  const b = board;
  showToast("Note deleted", async () => {
    const back = await act(api("POST", "/api/notes", { text: note.text, x: note.x, y: note.y, ...boardOf(b), color: note.color }));
    if (back && !b.notes.some((other) => other.id === back.id)) b.notes.push(back);
    if (b === board) renderBoard();
  });
}

// -- a task's own board

// Go from the board showing to another: writing on a note there ends (and is kept), its notes are taken off the page,
// and its whiteboard is put behind (the shared board's, kept loaded) or let go (a task's).
function useBoard(next) {
  if (next === board) return;
  if (board.editingId !== null && document.activeElement instanceof HTMLElement) document.activeElement.blur();
  for (const el of board.elements.values()) el.remove();
  board.elements.clear();
  board.pointers.clear();
  board.drag = null;
  boardEl.classList.remove("panning");
  if (board.tldrawReady) board.tldraw.setShown(false);
  if (board.taskId !== null) closeBoard(board);
  else board.host?.classList.add("parked");
  board = next;
  board.host?.classList.remove("parked");
  // What changed while it was away is read again when it shows.
  board.isStale = true;
  if (board.view) applyView();
}

function closeBoard(b) {
  b.isClosed = true;
  if (b.tldrawMounting && !b.tldrawReady) return;
  b.tldraw?.unmount();
  b.host?.remove();
  b.tldraw = null;
  b.host = null;
  b.tldrawReady = false;
}

// Show a task's (or a list's) own board in place of the tasks, as its whiteboard or its sticky notes (what it was
// given decides, when it was not given both).
async function openTaskBoard(taskId, kind) {
  const task = taskById(taskId);
  if (!task || task.board === "none") return;
  await act(loadBoardSetup());
  if (state.taskBoard !== taskId) {
    const next = newBoard(taskId);
    useBoard(next);
    state.taskBoard = taskId;
  }
  const hasWhiteboard = boards.setup?.kind === "tldraw" && task.board !== "stickies";
  const wanted = task.board === "whiteboard" ? "whiteboard" : task.board === "stickies" ? "stickies" : kind || "whiteboard";
  document.body.classList.add("view-notes", "task-board");
  markTabs(hasWhiteboard && wanted === "whiteboard" ? "whiteboard" : "notes");
  if (board.isLoaded) await setBoardKind(hasWhiteboard ? wanted : "stickies");
  else {
    board.kind = hasWhiteboard ? wanted : "stickies";
    await showBoard();
  }
}

// Back to the shared board (behind), the tasks showing.
function leaveTaskBoard() {
  if (state.taskBoard === null) return;
  state.taskBoard = null;
  document.body.classList.remove("task-board");
  useBoard(sharedBoard);
  showBoardHead();
}

function backToTask() {
  const id = state.taskBoard;
  setView("tasks");
  if (id !== null && taskById(id)) select(id);
}

document.getElementById("board-back").addEventListener("click", backToTask);

// -- dependencies: what blocks a task, list or list item (its blocked_by) and what it blocks (its blocking), kept with
// the list. A list is done once its items are, so an item leads into its list; the project's graph draws it all.

const KIND_NAME = { task: "Task", list: "List", item: "List item" };
const SYMBOL_PATH = {
  task: "M8 2a6 6 0 1 1 0 12A6 6 0 0 1 8 2z",
  list: "M3 3h10v10H3z",
  item: "M8 1.5 14.5 8 8 14.5 1.5 8z",
};
const GRAPH_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="3.5" width="6" height="5" rx="1.2"/><rect x="15.5" y="3.5" width="6" height="5" rx="1.2"/><rect x="9" y="15.5" width="6" height="5" rx="1.2"/><path d="M8.5 6h7"/><path d="M5.5 8.5v3.5a2 2 0 0 0 2 2H12v1.5"/><path d="M18.5 8.5v3.5a2 2 0 0 1-2 2H12"/></svg>';

// Every task, list and item on the list, all projects (GET /api/tasks), for the search: fetched when a search box is
// first used, and again once the list has changed since.
const everything = { tasks: [], version: null, loading: null };

function loadEverything() {
  if (everything.version === state.version && everything.version !== null) return Promise.resolve(everything.tasks);
  everything.loading ??= api("GET", "/api/tasks")
    .then((data) => {
      everything.tasks = data.tasks;
      everything.version = data.version;
      return everything.tasks;
    })
    .finally(() => {
      everything.loading = null;
    });
  return everything.loading;
}

// A task as a node: a task, a list, or an item (a task on a list). A blocker's summary says it outright.
function kindOf(thing) {
  if (thing.kind === "list") return "list";
  return thing.kind === "item" || (thing.list_id ?? null) !== null ? "item" : "task";
}

// Its colour: its own, or its project's (a task says shown_color; a blocker's summary says color).
function colorOf(thing) {
  return thing.shown_color || thing.color || projectById(thing.project_id)?.color || "blue";
}

function codeOf(thing) {
  return thing.code || `#${thing.id}`;
}

function codeEl(thing, extraClass = "") {
  return h("span", { class: `item-code ${extraClass}`.trim(), title: "Its code: its project's short code and its number there" }, codeOf(thing));
}

function symbolEl(thing, extraClass = "") {
  const kind = kindOf(thing);
  return h("span", {
    class: `symbol ${extraClass}`.trim(), "data-note-color": colorOf(thing), title: KIND_NAME[kind],
    html: `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="${SYMBOL_PATH[kind]}"/></svg>`,
  });
}

// What the page knows of a task by id: the project's own, or one from elsewhere it has seen.
function knownTask(id) {
  return taskById(id) || everything.tasks.find((task) => task.id === id);
}

function waitsOn(id) {
  return (knownTask(id)?.blocked_by || []).map((ref) => ref.id);
}

function blocks(id) {
  return (knownTask(id)?.blocking || []).map((ref) => ref.id);
}

// What it still waits on: its blockers not done yet.
function openBlockers(task) {
  return (task.blocked_by || []).filter((ref) => ref.status !== "done");
}

// Whether `to` can be reached from `from` along what blocks what (an item leading into its list), over every task the
// page knows.
function leadsTo(from, to) {
  const tasks = new Map([...everything.tasks, ...state.tasks].map((task) => [task.id, task]));
  const seen = new Set();
  const stack = [from];
  while (stack.length) {
    const id = stack.pop();
    if (id === to) return true;
    if (seen.has(id)) continue;
    seen.add(id);
    const task = tasks.get(id);
    if (!task) continue;
    stack.push(...task.blocking.map((ref) => ref.id));
    if (task.list_id !== null) stack.push(task.list_id);
  }
  return false;
}

// Why `to` cannot wait on `from`, or null when it can: only itself, or what it already waits on.
function whyNotEdge(from, to) {
  if (from === to) return "Something cannot wait on itself.";
  if (waitsOn(to).includes(from)) return `“${knownTask(to)?.title}” already waits on “${knownTask(from)?.title}”.`;
  return null;
}

// Whether `to` waiting on `from` closes a circle: `from` already waits on `to`, directly or through other things.
function makesCircle(from, to) {
  return leadsTo(to, from);
}

function titleOf(id) {
  return knownTask(id)?.title || "that";
}

// Make `to` wait on `from`; it answers whether it did.
async function addEdge(from, to, { isQuiet = false } = {}) {
  const why = whyNotEdge(from, to);
  if (why) {
    showToast(why);
    return false;
  }
  const wasInCircle = Boolean(knownTask(to)?.in_circle);
  const fromTitle = titleOf(from);
  const updated = await act(api("POST", `/api/tasks/${to}/blockers`, { blocker_id: from }));
  if (!updated) return false;
  depsChanged(updated);
  if (!isQuiet) {
    showToast(updated.in_circle && !wasInCircle
      ? `Added, and it makes a circle: “${fromTitle}” already waits on “${updated.title}”, so neither can start until one link is removed.`
      : `“${updated.title}” now waits on “${fromTitle}”`, () => removeEdge(from, to, { isQuiet: true }));
  }
  return true;
}

async function removeEdge(from, to, { isQuiet = false } = {}) {
  const fromTitle = titleOf(from);
  const updated = await act(api("DELETE", `/api/tasks/${to}/blockers/${from}`));
  if (!updated) return;
  depsChanged(updated);
  if (!isQuiet) showToast(`“${updated.title}” no longer waits on “${fromTitle}”`, () => addEdge(from, to, { isQuiet: true }));
}

// After a change to what blocks what: the task open shows it, and the list (and the graph, when open) catch up.
function depsChanged(updated) {
  if (state.selectedId === updated.id) showDetail(updated);
  else if (state.detail) loadDetail();
  refresh();
}

function setColor(task, color) {
  patch(task.id, { color: color || "" });
}

// Where it is, when that is not plainly here: "in Packing" for a list item, the project's name for one elsewhere.
function whereText(thing) {
  const where = [];
  if (thing.project_id !== state.projectId) where.push(`in ${projectById(thing.project_id)?.name || "another project"}`);
  if ((thing.list_id ?? null) !== null) where.push(`on ${knownTask(thing.list_id)?.title || "a list"}`);
  return where.join(", ");
}

function depRow(ref, onRemove) {
  return h("li", { class: `dep ${ref.status}`, "data-task-id": ref.id },
    symbolEl(ref),
    codeEl(ref),
    h("button", { type: "button", class: "dep-title", title: "Open it", onclick: () => openThing(ref) }, ref.title),
    whereText(ref) ? h("span", { class: "dep-where" }, whereText(ref)) : null,
    h("span", { class: `pill ${ref.status}` }, PILL_TEXT[ref.status]),
    h("button", { type: "button", class: "dep-remove", title: "Remove", "aria-label": `Remove “${ref.title}”`, onclick: onRemove }, "×"),
  );
}

// Open a task the panel names: here when it is in the project showing, else in its own project.
function openThing(ref) {
  if (ref.project_id === state.projectId) select(ref.id);
  else goToHit({ kind: kindOf(ref) === "list" ? "list" : "task", id: ref.id, project_id: ref.project_id });
}

function renderDependencies(task) {
  const stillOpen = openBlockers(task);
  const what = KIND_NAME[kindOf(task)].toLowerCase();
  return h("div", { class: "block deps", id: "detail-deps" },
    h("div", { class: "deps-head" },
      h("div", { class: "label" }, "Blocked by"),
      stillOpen.length ? h("span", { class: "waiting-chip" }, `Waiting on ${stillOpen.length}`)
        : task.blocked_by.length ? h("span", { class: "clear-chip" }, "Ready: all done") : null,
    ),
    task.in_circle ? h("div", { class: "circle-warning", id: "deps-circle" },
      "In a circle: through these links it ends up waiting on itself, so it can't start until one of them is removed.") : null,
    task.blocked_by.length
      ? h("ul", { class: "dep-list", id: "deps-before" }, task.blocked_by.map((ref) => depRow(ref, () => removeEdge(ref.id, task.id))))
      : h("div", { class: "deps-empty" }, `Nothing blocks this ${what}.`),
    depSearch(task, "before"),
    h("div", { class: "deps-head" }, h("div", { class: "label" }, "Blocking")),
    task.blocking.length
      ? h("ul", { class: "dep-list", id: "deps-after" }, task.blocking.map((ref) => depRow(ref, () => removeEdge(task.id, ref.id))))
      : h("div", { class: "deps-empty" }, `This ${what} blocks nothing.`),
    depSearch(task, "after"),
    h("button", { type: "button", class: "btn small", id: "deps-show-graph", onclick: () => openGraph(task.id) },
      h("span", { html: GRAPH_SVG }), "Show in the project's graph"),
  );
}

// A box to add to "Blocked by" ("before") or "Blocking" ("after"): typing a name or a code (MOHO-8) offers tasks, lists
// and items as it goes, this project's first, then other projects'. One that would make a circle says so.
function depSearch(task, side) {
  const input = h("input", {
    class: "dep-search", id: `deps-search-${side}`, "data-part": OWN_PART, autocomplete: "off", spellcheck: "false",
    role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list", "aria-controls": `deps-suggest-${side}`,
    placeholder: side === "before" ? "Add a blocker: type a name or code" : "Add something this blocks: type a name or code",
  });
  const results = h("div", { class: "dep-suggest", role: "listbox", id: `deps-suggest-${side}` });
  results.hidden = true;
  let offered = [];
  let active = -1;
  const allowedIndexes = () => offered.map((offer, index) => (offer.why ? -1 : index)).filter((index) => index >= 0);
  const pick = (other) => {
    input.value = "";
    results.hidden = true;
    state.focusDepSearch = side;
    if (side === "before") addEdge(other.id, task.id);
    else addEdge(task.id, other.id);
  };
  const matches = (other, query) => other.title.toLowerCase().includes(query) || codeOf(other).toLowerCase().includes(query);
  const draw = () => {
    const query = input.value.trim().toLowerCase();
    if (!query) {
      results.hidden = true;
      input.setAttribute("aria-expanded", "false");
      return;
    }
    const taken = new Set(side === "before" ? waitsOn(task.id) : blocks(task.id));
    const here = new Set(state.tasks.map((other) => other.id));
    const candidates = [...state.tasks, ...everything.tasks.filter((other) => !here.has(other.id))];
    offered = candidates
      .filter((other) => other.id !== task.id && !taken.has(other.id) && matches(other, query))
      .slice(0, 8)
      .map((other) => {
        const [from, to] = side === "before" ? [other.id, task.id] : [task.id, other.id];
        return { task: other, why: whyNotEdge(from, to), circle: makesCircle(from, to) };
      });
    if (!allowedIndexes().includes(active)) active = allowedIndexes()[0] ?? -1;
    results.replaceChildren(...(offered.length ? offered.map(({ task: other, why, circle }, index) => h("div", {
      class: "dep-suggestion" + (why ? " refused" : "") + (index === active ? " active" : ""), role: "option",
      "aria-disabled": why ? "true" : null, "aria-selected": String(index === active),
      onpointerdown: (event) => { event.preventDefault(); if (!why) pick(other); },
    },
      h("div", { class: "dep-suggestion-main" }, symbolEl(other), codeEl(other), h("span", { class: "dep-option-title" }, other.title),
        whereText(other) ? h("span", { class: "dep-where" }, whereText(other)) : null, h("span", { class: `pill ${other.status}` }, PILL_TEXT[other.status])),
      why ? h("div", { class: "dep-why" }, why) : circle ? h("div", { class: "dep-circle" }, "Makes a circle") : null,
    )) : [h("div", { class: "dep-none" }, "Nothing matches.")]));
    results.hidden = false;
    input.setAttribute("aria-expanded", "true");
  };
  input.addEventListener("input", () => { active = -1; draw(); });
  input.addEventListener("focus", () => {
    draw();
    // Other projects' tasks join the offer once fetched.
    loadEverything().then(() => { if (document.activeElement === input) draw(); }, () => {});
  });
  input.addEventListener("blur", () => setTimeout(() => { results.hidden = true; input.setAttribute("aria-expanded", "false"); }, 120));
  input.addEventListener("keydown", (event) => {
    const allowed = allowedIndexes();
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!allowed.length) return;
      const at = allowed.indexOf(active);
      active = allowed[(at + (event.key === "ArrowDown" ? 1 : allowed.length - 1)) % allowed.length];
      draw();
    } else if (event.key === "Enter") {
      event.preventDefault();
      const offer = offered[active];
      if (offer && !offer.why) pick(offer.task);
      else if (offered.length) showToast(offered[0].why || "Pick one from the list.");
    } else if (event.key === "Escape") {
      input.value = "";
      draw();
    }
  });
  if (state.focusDepSearch === side) {
    state.focusDepSearch = null;
    setTimeout(() => input.focus(), 0);
  }
  return h("div", { class: "dep-add" }, input, results);
}

// The colour of a task, list or item: its project's, unless one is picked from the sticky notes' colours.
function openColorPicker(anchor, task) {
  const project = projectById(task.project_id);
  const own = task.color || null;
  showMenu(anchor, [
    { label: `Project's colour (${colorName(project?.color || "blue")})`, isOn: own === null,
      icon: h("span", { class: "swatch-dot", "data-note-color": project?.color || "blue" }), run: () => setColor(task, null) },
    "-",
    ...NOTE_COLORS.map((color) => ({ label: colorName(color), isOn: own === color,
      icon: h("span", { class: "swatch-dot", "data-note-color": color }), run: () => setColor(task, color) })),
  ]);
}

function symbolButton(task) {
  return h("button", { type: "button", class: "symbol-btn", id: "detail-symbol", title: `${KIND_NAME[kindOf(task)]} · click to pick its colour`,
    "aria-label": "Pick its colour", onclick: (event) => openColorPicker(event.currentTarget, task) }, symbolEl(task, "big"));
}

// -- the project's graph: hidden until opened (the graph button, or a link to it), then over the tasks

const graph = { isOpen: false, mounted: null, showDone: true, drawnFor: null, hiddenCount: 0, preloading: null };
const GRAPH_KEY_SHOWN = "mlem-graph-key";

// How the project's graph is drawn, kept with the project: which way it runs, whether what is not linked to anything
// is left out, and which lists show their items.
function graphSettings() {
  const project = currentProject();
  return {
    direction: project?.graph_direction === "right" ? "right" : "down",
    hideUnlinked: project?.graph_hide_unlinked !== false,
    openLists: project?.graph_open_lists || [],
  };
}

const GRAPH_SETTING_FIELDS = { direction: "graph_direction", hideUnlinked: "graph_hide_unlinked", openLists: "graph_open_lists" };

// Change how the graph is drawn: at once on screen, then kept with the project.
function changeGraphSettings(changes, { refit = false, redraw = true } = {}) {
  const project = currentProject();
  if (!project) return;
  const body = Object.fromEntries(Object.entries(changes).map(([name, value]) => [GRAPH_SETTING_FIELDS[name], value]));
  Object.assign(project, body);
  if (redraw) drawGraph({ refit });
  act(api("PATCH", `/api/projects/${project.id}`, body)).then((saved) => {
    if (saved) loadProjects();
  });
}

function markGraphControls() {
  const settings = graphSettings();
  for (const button of document.querySelectorAll("#graph-direction [data-direction]")) {
    button.setAttribute("aria-pressed", String(button.dataset.direction === settings.direction));
  }
  const unlinked = document.getElementById("graph-unlinked");
  unlinked.setAttribute("aria-pressed", String(settings.hideUnlinked));
  unlinked.textContent = settings.hideUnlinked && graph.hiddenCount ? `Hide unlinked (${graph.hiddenCount} hidden)` : "Hide unlinked";
}

for (const button of document.querySelectorAll("#graph-direction [data-direction]")) {
  button.addEventListener("click", () => changeGraphSettings({ direction: button.dataset.direction }, { refit: true }));
}
document.getElementById("graph-unlinked").addEventListener("click", () => changeGraphSettings({ hideUnlinked: !graphSettings().hideUnlinked }, { refit: true }));

function toggleList(listId, isOpen = null) {
  const open = new Set(graphSettings().openLists);
  const wantsOpen = isOpen ?? !open.has(listId);
  if (wantsOpen) open.add(listId);
  else open.delete(listId);
  changeGraphSettings({ openLists: [...open].sort((a, b) => a - b) });
}

// What the graph draws: the project's cards (a list's items only while the list shows them; with Hide unlinked, only
// what blocks or waits on something), the cards of other projects linked to them, and the lines between them (a line
// to or from an item of a folded list goes to the list).
function graphPicture() {
  const settings = graphSettings();
  const own = state.tasks.filter((task) => graph.showDone || task.status !== "done" || task.kind === "list");
  const present = new Map(own.map((task) => [task.id, task]));
  const outside = new Map();
  for (const task of own) {
    for (const ref of [...task.blocked_by, ...task.blocking]) {
      if (!present.has(ref.id) && ref.project_id !== state.projectId && (graph.showDone || ref.status !== "done")) outside.set(ref.id, ref);
    }
  }
  const isThere = (id) => present.has(id) || outside.has(id);
  const edges = [];
  const edgeKeys = new Set();
  const link = (from, to) => {
    const key = `${from}-${to}`;
    if (edgeKeys.has(key) || !isThere(from) || !isThere(to)) return;
    edgeKeys.add(key);
    edges.push({ from, to });
  };
  for (const task of own) {
    task.blocked_by.forEach((ref) => link(ref.id, task.id));
    task.blocking.forEach((ref) => link(task.id, ref.id));
  }
  const linked = new Set(edges.flatMap((edge) => [edge.from, edge.to]));
  const itemsOf = (list) => own.filter((task) => task.list_id === list.id);
  const isLinked = (task) => linked.has(task.id) || (task.kind === "list" && itemsOf(task).some((item) => linked.has(item.id)));
  const statusOf = (id) => (present.get(id) || outside.get(id)).status;
  const autoOpen = new Set();
  let picture = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const open = new Set([...settings.openLists, ...autoOpen]);
    const shown = new Set(outside.keys());
    const nodes = [];
    let hiddenCount = 0;
    for (const task of own) {
      if (task.list_id !== null && present.has(task.list_id)) continue;
      if (settings.hideUnlinked && !isLinked(task)) {
        hiddenCount += 1;
        continue;
      }
      shown.add(task.id);
      nodes.push(task);
    }
    for (const list of nodes.filter((task) => task.kind === "list")) {
      if (!open.has(list.id)) continue;
      for (const item of itemsOf(list)) {
        if (settings.hideUnlinked && !linked.has(item.id)) continue;
        shown.add(item.id);
        nodes.push(item);
      }
    }
    const shownAs = (id) => {
      if (shown.has(id)) return id;
      const listId = present.get(id)?.list_id;
      return listId !== undefined && listId !== null && shown.has(listId) ? listId : null;
    };
    const lines = new Map();
    for (const edge of edges) {
      const from = shownAs(edge.from);
      const to = shownAs(edge.to);
      if (from === null || to === null || from === to) continue;
      const isDirect = from === edge.from && to === edge.to;
      const kind = statusOf(edge.from) === "done" ? "met" : "block";
      const key = `${from}-${to}`;
      const known = lines.get(key);
      lines.set(key, {
        from, to,
        kind: known?.kind === "block" ? "block" : kind,
        removeFrom: isDirect && !known ? edge.from : 0,
        removeTo: isDirect && !known ? edge.to : 0,
      });
    }
    for (const node of nodes) {
      if (node.list_id !== null && shown.has(node.list_id)) {
        lines.set(`${node.id}-${node.list_id}`, { from: node.id, to: node.list_id, kind: "part", removeFrom: 0, removeTo: 0 });
      }
    }
    picture = { nodes, lines: [...lines.values()], open, hiddenCount };
    // A folded list can draw a circle that is not there (one of its items blocks what the list waits on): such a list
    // shows its items.
    const folded = nodes.filter((node) => node.kind === "list" && !open.has(node.id)).map((node) => node.id);
    const looping = loopingLists(picture.lines, folded);
    if (!looping.length || looping.every((id) => autoOpen.has(id))) break;
    looping.forEach((id) => autoOpen.add(id));
  }
  graph.hiddenCount = picture.hiddenCount;
  const allIds = [...picture.nodes.map((node) => node.id), ...outside.keys()];
  const circles = circlesOf(allIds, picture.lines);
  const order = new Map(state.tasks.map((task, index) => [task.id, index]));
  const ownNodes = picture.nodes.map((task) => {
    const waiting = openBlockers(task).length;
    let note = waiting ? `Waiting on ${waiting}` : "";
    let fold = "";
    if (task.kind === "list") {
      const items = itemsOf(task);
      const linkedItems = items.filter((item) => linked.has(item.id)).length;
      const isOpen = picture.open.has(task.id);
      const hiddenItems = isOpen && settings.hideUnlinked ? items.length - linkedItems : 0;
      note = `${task.items_done} of ${task.items_total} done${hiddenItems ? ` · ${hiddenItems} unlinked hidden` : ""}`;
      const showable = settings.hideUnlinked ? linkedItems : items.length;
      fold = !showable ? "" : isOpen ? "▾ Hide items" : `▸ ${showable} ${settings.hideUnlinked ? "linked" : plural(showable, "item").replace(/^\d+ /, "")}`;
      if (items.length && !showable) note += " · no item linked";
    }
    if (circles.has(task.id)) note = `In a circle${note ? ` · ${note}` : ""}`;
    return { id: task.id, kind: kindOf(task), listId: picture.open.has(task.list_id) ? task.list_id : null, code: codeOf(task), title: task.title,
      color: colorOf(task), status: task.status, order: order.get(task.id) ?? 0, note, fold, inCircle: circles.has(task.id), isOutside: false };
  });
  const outsideNodes = [...outside.values()].map((ref, index) => ({
    id: ref.id, kind: ref.kind, listId: null, code: ref.code, title: ref.title, color: ref.color, status: ref.status,
    order: state.tasks.length + index, note: circles.has(ref.id) ? "In a circle" : `In ${projectById(ref.project_id)?.name || "another project"}`,
    fold: "", inCircle: circles.has(ref.id), isOutside: true,
  }));
  const colors = new Map([...ownNodes, ...outsideNodes].map((node) => [node.id, node.color]));
  return {
    nodes: [...ownNodes, ...outsideNodes],
    lines: picture.lines.map((line) => ({
      ...line,
      kind: line.kind !== "part" && circles.get(line.from) !== undefined && circles.get(line.from) === circles.get(line.to) ? "loop" : line.kind,
      color: colors.get(line.to) || "grey",
    })),
  };
}

// The cards in a circle of the lines drawn, each with its circle's number (strongly connected parts of more than one).
function circlesOf(ids, lines) {
  const after = new Map(ids.map((id) => [id, []]));
  for (const line of lines) after.get(line.from)?.push(line.to);
  const index = new Map();
  const low = new Map();
  const stack = [];
  const onStack = new Set();
  const circle = new Map();
  let counter = 0;
  let circles = 0;
  const visit = (id) => {
    index.set(id, counter);
    low.set(id, counter);
    counter += 1;
    stack.push(id);
    onStack.add(id);
    for (const next of after.get(id) || []) {
      if (!index.has(next)) {
        visit(next);
        low.set(id, Math.min(low.get(id), low.get(next)));
      } else if (onStack.has(next)) {
        low.set(id, Math.min(low.get(id), index.get(next)));
      }
    }
    if (low.get(id) === index.get(id)) {
      const part = [];
      let member;
      do {
        member = stack.pop();
        onStack.delete(member);
        part.push(member);
      } while (member !== id);
      if (part.length > 1) {
        circles += 1;
        part.forEach((one) => circle.set(one, circles));
      }
    }
  };
  ids.forEach((id) => { if (!index.has(id)) visit(id); });
  return circle;
}

// The folded lists in a circle of the lines drawn.
function loopingLists(lines, folded) {
  const after = new Map();
  for (const line of lines) {
    if (!after.has(line.from)) after.set(line.from, []);
    after.get(line.from).push(line.to);
  }
  return folded.filter((id) => {
    const stack = [...(after.get(id) || [])];
    const seen = new Set();
    while (stack.length) {
      const next = stack.pop();
      if (next === id) return true;
      if (seen.has(next)) continue;
      seen.add(next);
      stack.push(...(after.get(next) || []));
    }
    return false;
  });
}

function drawGraph({ refit = false } = {}) {
  const project = currentProject();
  document.getElementById("graph-title").textContent = `${project?.name || "This project"}: what blocks what`;
  if (!graph.mounted) {
    markGraphControls();
    return;
  }
  const picture = graphPicture();
  markGraphControls();
  showGraphEmpty(picture.nodes.length === 0);
  const isNewProject = graph.drawnFor !== state.projectId;
  graph.drawnFor = state.projectId;
  graph.mounted.setGraph(picture.nodes, picture.lines, graphSettings().direction);
  if (refit || isNewProject) setTimeout(() => graph.mounted.fit(graphKeyWidth()), 30);
}

// The graph's drawing code is large: it is fetched ahead (once the page is idle, on a computer, and as soon as the
// pointer comes to the graph button), so the graph opens at once.
function preloadGraph() {
  graph.preloading ??= loadBoardSetup()
    .then((setup) => (setup.kind === "tldraw" ? loadWhiteboard(setup) : null))
    .catch(() => {
      graph.preloading = null;
    });
  return graph.preloading;
}

// Nothing to draw: say why, and how to start.
function showGraphEmpty(isEmpty) {
  const empty = document.getElementById("graph-empty");
  empty.hidden = !isEmpty;
  if (!isEmpty) return;
  empty.textContent = graphSettings().hideUnlinked && state.tasks.length
    ? "Nothing in this project blocks anything yet. Open a task and add what blocks it under “Blocked by”, or turn off Hide unlinked to see everything."
    : "This project has no tasks yet.";
}

function showGraphLoading(text) {
  const loading = document.getElementById("graph-loading");
  loading.hidden = text === null;
  if (text !== null) loading.textContent = text;
}

async function openGraph(focusId = null) {
  graph.isOpen = true;
  document.body.classList.add("view-graph");
  const url = new URL(location.href);
  url.searchParams.set("view", "graph");
  url.searchParams.set("project", String(state.projectId));
  url.searchParams.delete("task");
  history.replaceState(history.state, "", url);
  // Shown from an item: its list opens on the graph.
  const focused = focusId !== null ? taskById(focusId) : null;
  if (focused && focused.list_id !== null && !graphSettings().openLists.includes(focused.list_id)) {
    changeGraphSettings({ openLists: [...graphSettings().openLists, focused.list_id] }, { redraw: false });
  }
  if (!graph.mounted) showGraphLoading("Opening the graph…");
  drawGraph();
  let setup;
  try {
    setup = await loadBoardSetup();
    if (setup.kind !== "tldraw") {
      showGraphLoading("The graph is drawn on the whiteboard, which this copy of mlem does not have.");
      return;
    }
    await loadWhiteboard(setup);
  } catch (error) {
    showGraphLoading(`Could not open the graph: ${error.message}`);
    return;
  }
  if (!graph.isOpen) return;
  const isFirst = !graph.mounted;
  if (isFirst) {
    const picture = graphPicture();
    graph.drawnFor = state.projectId;
    graph.mounted = window.mlemTldrawGraph.mount(document.getElementById("graph-host"), {
      licenseKey: setup.license_key,
      nodes: picture.nodes,
      lines: picture.lines,
      direction: graphSettings().direction,
      leftInset: graphKeyWidth(),
      hooks: {
        open: (id) => {
          const ref = knownTask(id) || graphRef(id);
          closeGraph();
          if (ref) openThing(ref);
        },
        copyLink: (id) => {
          const task = knownTask(id) || graphRef(id);
          if (task) copyLink(linkTo(kindOf(task) === "list" ? "list" : "task", task.id, task.link), `“${task.title}”`);
        },
        toggleList,
        addEdge,
        removeEdge,
        showError: showToast,
      },
    });
    markGraphControls();
    showGraphEmpty(picture.nodes.length === 0);
  } else {
    drawGraph();
  }
  await graph.mounted.ready;
  showGraphLoading(null);
  if (focused && graphSettings().hideUnlinked && !focused.blocked_by.length && !focused.blocking.length) {
    showToast(`“${focused.title}” blocks nothing and waits on nothing, so the graph hides it. Turn off Hide unlinked to see it.`);
  }
  if (focusId !== null) graph.mounted.focus(focusId);
  else if (!isFirst) graph.mounted.fit(graphKeyWidth());
}

// A card on the graph from another project: what the project's tasks say of it.
function graphRef(id) {
  for (const task of state.tasks) {
    const ref = [...task.blocked_by, ...task.blocking].find((other) => other.id === id);
    if (ref) return ref;
  }
  return null;
}

function closeGraph() {
  graph.isOpen = false;
  document.body.classList.remove("view-graph");
  const url = new URL(location.href);
  url.searchParams.delete("view");
  history.replaceState(history.state, "", url);
}

// How much of the graph's left the key covers, so the whole graph is shown beside it.
function graphKeyWidth() {
  const key = document.getElementById("graph-key");
  return key.hidden ? 0 : key.getBoundingClientRect().width + 24;
}

function showGraphKey(isShown) {
  localStorage.setItem(GRAPH_KEY_SHOWN, isShown ? "1" : "0");
  document.getElementById("graph-key").hidden = !isShown;
  document.getElementById("graph-key-toggle").setAttribute("aria-pressed", String(isShown));
}

showGraphKey(localStorage.getItem(GRAPH_KEY_SHOWN) !== "0");
document.getElementById("graph-key-toggle").addEventListener("click", () => showGraphKey(document.getElementById("graph-key").hidden));
document.getElementById("graph-key-close").addEventListener("click", () => showGraphKey(false));
const openGraphButton = document.getElementById("open-graph");
openGraphButton.addEventListener("click", () => (graph.isOpen ? closeGraph() : openGraph()));
openGraphButton.addEventListener("pointerenter", preloadGraph);
openGraphButton.addEventListener("focus", preloadGraph);
document.getElementById("graph-close").addEventListener("click", closeGraph);
document.getElementById("graph-link").addEventListener("click", () => copyLink(currentProject()?.graph_link || `${location.origin}/open/graph/${state.projectId}`, "this project's graph"));
document.getElementById("graph-fit").addEventListener("click", () => graph.mounted?.fit(graphKeyWidth()));
document.getElementById("graph-done").addEventListener("click", (event) => {
  graph.showDone = !graph.showDone;
  event.currentTarget.setAttribute("aria-pressed", String(graph.showDone));
  drawGraph();
});
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && graph.isOpen && !document.getElementById("menu")) closeGraph(); });

// The project's whiteboard, brought to the shapes given (tldraw shape ids, "shape:..."): what "On the canvas" in a
// task's details opens (a task made from the whiteboard keeps them as its canvas_ref). A link does the same with
// ?view=whiteboard&project=<id>&shapes=<id>,<id>.
async function showShapesOnWhiteboard(projectId, shapeIds) {
  if (projectId !== null && projectId !== undefined) await setProject(projectId, { isQuiet: true });
  await setView("whiteboard");
  if (!wantsWhiteboard()) return;
  await mountTldraw(boards.setup);
  board.tldraw?.focusShapes(shapeIds);
  board.tldraw?.selectShapes(shapeIds);
}

// -- the tabs

// Tasks, Stickies (the shared board's sticky notes), or Whiteboard (the shared board's whiteboard). Stickies and
// Whiteboard show the same stretch of the board.
async function setView(view) {
  if (view === "whiteboard" && boards.setup && boards.setup.kind !== "tldraw") view = "notes";
  leaveTaskBoard();
  state.view = view;
  document.body.classList.toggle("view-notes", view !== "tasks");
  markTabs(view);
  const url = new URL(location.href);
  if (view !== "tasks") url.searchParams.set("view", view);
  else url.searchParams.delete("view");
  history.replaceState(history.state, "", url);
  if (view === "tasks") {
    if (board.tldrawReady) board.tldraw.setShown(false);
    return;
  }
  await setBoardKind(view === "whiteboard" ? "whiteboard" : "stickies");
}

// The tab lit: Tasks, or the kind of board showing. A task's own board lights Stickies or Whiteboard as the shared
// board does (its bar above says whose board it is), so the tabs always say what is on screen.
function markTabs(view) {
  for (const tab of document.querySelectorAll(".tabs [data-view]")) {
    const isOn = tab.dataset.view === view;
    tab.classList.toggle("on", isOn);
    tab.setAttribute("aria-selected", String(isOn));
  }
}

for (const tab of document.querySelectorAll(".tabs [data-view]")) {
  tab.addEventListener("click", () => setView(tab.dataset.view));
}

// -- live updates -----------------------------------------------------------

// The tasks of the project showing.
function tasksPath() {
  return state.projectId === null ? "/api/tasks" : `/api/tasks?project=${state.projectId}`;
}

async function refresh() {
  const projectId = state.projectId;
  const data = await api("GET", tasksPath());
  // The page went to another project meanwhile: that one's list is on its way.
  if (projectId === state.projectId) applyList(data);
}

function applyList(data) {
  const changed = data.version !== state.version;
  state.timeZone = data.time_zone || null;
  state.tasks = data.tasks;
  state.version = data.version;
  if (state.labelFilter && !state.tasks.some((task) => (task.labels || []).includes(state.labelFilter))) state.labelFilter = null;
  if (state.selectedId !== null && !state.tasks.some((task) => task.id === state.selectedId)) {
    state.selectedId = null;
  }
  // A link to one task (?task=<id>, as a link or a phone alert opens) shows that task once the list has loaded, its
  // section unfolded (a finished task's is folded at first) so its row shows as the one open, and marked.
  let linkedRow = null;
  if (!state.linkedShown) {
    state.linkedShown = true;
    const linkedId = Number(new URLSearchParams(location.search).get("task"));
    const linked = linkedId ? state.tasks.find((task) => task.id === linkedId) : undefined;
    if (linked) {
      const row = linked.list_id !== null ? state.tasks.find((task) => task.id === linked.list_id) || linked : linked;
      state.selectedId = linked.id;
      state.collapsed.delete(sectionKeyOf(row));
      document.body.classList.add("show-detail");
      linkedRow = row;
      state.linkedGlow = { id: row.id, at: performance.now() };
    }
  }
  if (state.selectedId === null && state.tasks.length) {
    const first = [pinnedTasks(), ...listSections().map((section) => section.items)].flat()[0];
    state.selectedId = first ? first.id : null;
  }
  renderList();
  if (graph.isOpen && (changed || graph.drawnFor !== state.projectId)) drawGraph();
  if (linkedRow) document.getElementById(`task-${linkedRow.id}`)?.scrollIntoView({ block: "nearest" });
  fetchDetailsAhead();
  if (changed) {
    loadDetail();
    loadVoiceStatus();
    // Anything in mlem changing moves the version, a note included: the board catches up now when it shows.
    sharedBoard.isStale = true;
    board.isStale = true;
    loadProjects();
    const shownTask = state.taskBoard !== null ? taskById(state.taskBoard) : null;
    if (shownTask === undefined || shownTask?.board === "none") {
      backToTask();
    } else if (isBoardShown()) {
      if (shownTask && !wantsWhiteboard() && board.kind === "whiteboard") showBoard();
      act(loadNotes());
      if (board.tldraw) {
        act(board.tldraw.refreshDrawing());
        board.tldraw.setNotesShown(notesShownOn(board));
      }
      showBoardHead();
    }
    redrawSettingsIfTask();
  }
}

// A task's settings follow the task while they show (its board removed, or changed from another screen).
function redrawSettingsIfTask() {
  if (state.settingsTask !== null && !isEditingSettings()) redrawSettings();
}

function isEditingSettings() {
  return document.getElementById("settings").contains(document.activeElement) && document.activeElement.matches("input, textarea");
}

// The board settings of the project showing (a project carries them under the same names).
function applySettings(settings) {
  state.settings = {
    notes_on_whiteboard: settings.notes_on_whiteboard,
    agents_on_whiteboard: settings.agents_on_whiteboard,
    agents_on_stickies: settings.agents_on_stickies,
  };
  if (sharedBoard.tldraw) sharedBoard.tldraw.setNotesShown(state.settings.notes_on_whiteboard);
}

// Whether a board's whiteboard shows its sticky notes: a project's by the project's settings, a task's by its own.
function notesShownOn(b) {
  if (b.taskId !== null) return taskById(b.taskId)?.notes_on_whiteboard !== false;
  return projectById(b.projectId)?.notes_on_whiteboard !== false;
}

// The live loop waits on the list of the project showing; going to another project ends the wait at once.
let liveWait = null;

function stopLiveWait() {
  liveWait?.abort();
}

async function liveLoop() {
  for (;;) {
    const projectId = state.projectId;
    liveWait = new AbortController();
    try {
      const url = new URL(tasksPath(), location.origin);
      url.searchParams.set("after", String(state.version));
      url.searchParams.set("wait", "25");
      const response = await fetch(url, { signal: liveWait.signal });
      if (!response.ok) throw new Error(`GET ${tasksPath()} failed (${response.status})`);
      const data = await response.json();
      if (projectId === state.projectId) applyList(data);
    } catch (error) {
      if (error.name !== "AbortError") await new Promise((resolve) => setTimeout(resolve, 3000));
    }
  }
}

// Which project the page opens on: the one a ?task=<id> link's task is in, else the one a ?note=<id> link's sticky
// note is in, else ?project=<id>, else the one last shown on this device, else the default one.
async function pickFirstProject() {
  const params = new URLSearchParams(location.search);
  const linkedTask = Number(params.get("task"));
  if (linkedTask) {
    const task = await api("GET", `/api/tasks/${linkedTask}`).catch(() => null);
    if (task && projectById(task.project_id)) return task.project_id;
  }
  const linkedNote = Number(params.get("note"));
  if (linkedNote) {
    const note = await api("GET", `/api/notes/${linkedNote}`).catch(() => null);
    if (note && projectById(note.project_id)) {
      state.linkedNote = note;
      return note.project_id;
    }
  }
  const wanted = Number(params.get("project")) || Number(localStorage.getItem(PROJECT_KEY));
  return projectById(wanted)?.id ?? defaultProject()?.id ?? null;
}

// -- the line between the list and the details

// The list's share of the width, in percent, as the owner last left it.
const LIST_WIDTH_KEY = "mlem-list-width";
const paneDivider = document.getElementById("pane-divider");

function listWidthNow() {
  const main = paneDivider.parentElement;
  return main.clientWidth ? (document.getElementById("list").offsetWidth / main.clientWidth) * 100 : 44;
}

// The page's rule keeps either side from getting too narrow; what is kept is what the panes show.
function setListWidth(percent) {
  const main = paneDivider.parentElement;
  const width = main.clientWidth;
  const bounded = width ? Math.min(Math.max(percent, (260 / width) * 100), 100 - (321 / width) * 100) : percent;
  const share = Math.round(Math.min(Math.max(bounded, 10), 90) * 10) / 10;
  main.style.setProperty("--list-width", `${share}%`);
  paneDivider.setAttribute("aria-valuenow", String(Math.round(share)));
  return share;
}

function keepListWidth(percent) {
  localStorage.setItem(LIST_WIDTH_KEY, String(setListWidth(percent)));
}

function forgetListWidth() {
  localStorage.removeItem(LIST_WIDTH_KEY);
  paneDivider.parentElement.style.removeProperty("--list-width");
  paneDivider.setAttribute("aria-valuenow", String(Math.round(listWidthNow())));
}

paneDivider.addEventListener("pointerdown", (event) => {
  if (event.button !== 0) return;
  event.preventDefault();
  paneDivider.setPointerCapture(event.pointerId);
  paneDivider.classList.add("dragging");
  document.body.classList.add("resizing-panes");
});
paneDivider.addEventListener("pointermove", (event) => {
  if (!paneDivider.hasPointerCapture(event.pointerId)) return;
  const box = paneDivider.parentElement.getBoundingClientRect();
  setListWidth(((event.clientX - box.left) / box.width) * 100);
});
paneDivider.addEventListener("lostpointercapture", () => {
  paneDivider.classList.remove("dragging");
  document.body.classList.remove("resizing-panes");
  keepListWidth(listWidthNow());
});
paneDivider.addEventListener("dblclick", forgetListWidth);
paneDivider.addEventListener("keydown", (event) => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const step = event.shiftKey ? 10 : 2;
  keepListWidth(listWidthNow() + (event.key === "ArrowRight" ? step : -step));
});
{
  const kept = Number(localStorage.getItem(LIST_WIDTH_KEY));
  if (kept) setListWidth(kept);
}

async function boot() {
  setUpVoiceButton();
  // Opened from a link (/open/<kind>/<id>): handed to mlem's Mac app or Imbue Studio, or shown here from the page's
  // own address for it.
  const target = linkedTarget();
  if (target) {
    if (await handOver(target)) return;
    history.replaceState(history.state, "", pagePathOf(target));
  }
  const linkedView = new URLSearchParams(location.search).get("view");
  const linkedProject = Number(new URLSearchParams(location.search).get("project"));
  act(loadBoardSetup()).then(() => {
    if (boards.setup?.kind !== "tldraw" && state.view === "whiteboard") setView("notes");
  });
  const loaded = await loadProjects();
  if (!loaded) {
    showBanner("Could not load your projects; trying again.");
    setTimeout(boot, 3000);
    return;
  }
  state.projectId = await pickFirstProject();
  state.addProjectId = state.projectId;
  sharedBoard.projectId = state.projectId;
  localStorage.setItem(PROJECT_KEY, String(state.projectId));
  // A link to a project: the chip that names it flashes.
  renderProjectChip(Boolean(linkedProject) && linkedProject === state.projectId);
  renderAddProject();
  applySettings(currentProject());
  const linkedShapes = (new URLSearchParams(location.search).get("shapes") || "").split(",").filter(Boolean);
  if (linkedView === "whiteboard" && linkedShapes.length) {
    showShapesOnWhiteboard(null, linkedShapes);
    const url = new URL(location.href);
    url.searchParams.delete("shapes");
    history.replaceState(history.state, "", url);
  } else if (linkedView === "notes" || linkedView === "whiteboard") setView(linkedView);
  const firstLoad = refresh();
  firstLoad.then(liveLoop, (error) => { showBanner(error.message); setTimeout(liveLoop, 3000); });
  // A link to a project's graph opens it once the project's tasks are in; on a computer, the graph's drawing code is
  // fetched ahead once the page is idle, so it opens at once when asked for.
  if (linkedView === "graph") firstLoad.then(() => openGraph());
  else if (!isHandheld()) setTimeout(preloadGraph, 3000);
  // A link to a sticky note: its board opens with the note in the middle, picked out.
  const note = state.linkedNote;
  if (note) {
    state.linkedNote = null;
    await goToHit({ kind: "note", id: note.id, project_id: note.project_id, task_id: note.task_id });
    glowNote(note.id);
    const url = new URL(location.href);
    url.searchParams.delete("note");
    history.replaceState(history.state, "", url);
  }
}

boot();
