"""Mobile-first contact sheet for organizing captures without moving files."""


def render_organizer() -> bytes:
    return r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#f3efe7">
<title>Organize · Suv's Tiny Film Camera</title>
<style>
:root {
  color-scheme:light;
  --bg:#f3efe7; --surface:#fffdf8; --fg:#1d1b17; --muted:#746e64;
  --line:#d9d2c5; --accent:#e34f32; --accent-dark:#a82f1e;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  --mono:ui-monospace,"SFMono-Regular","SF Mono",Consolas,monospace;
}
* {box-sizing:border-box}
body {margin:0;background:var(--bg);color:var(--fg)}
main {width:min(1080px,100%);margin:auto;padding:12px 14px 40px}
body.selecting main {padding-bottom:100px}
h1,h2,p {margin:0}
h1 {font-size:20px;letter-spacing:-.04em;line-height:1.2;font-weight:750}
h2 {font-size:14px;font-weight:700}
a,button,input,select {font:inherit}
button,a {touch-action:manipulation}
button,.button {
  display:inline-flex;justify-content:center;align-items:center;gap:6px;
  min-height:40px;border:1px solid var(--line);border-radius:11px;
  background:var(--surface);color:var(--fg);padding:8px 13px;
  font-size:13px;font-weight:600;cursor:pointer;text-decoration:none
}
button:hover,.button:hover {border-color:var(--muted)}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible {outline:3px solid #4b78c2;outline-offset:2px}
button:disabled {opacity:.5;cursor:default}
[hidden] {display:none!important}
svg {width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
.primary {background:var(--accent);color:white;border-color:var(--accent);font-weight:700}
.danger {color:var(--accent-dark)}
.danger.primary {background:var(--accent-dark);color:white;border-color:var(--accent-dark)}
.subtle {color:var(--muted);font-size:12px;line-height:1.5}
.visually-hidden {position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
.header {display:flex;align-items:center;gap:11px;margin:2px 0 12px}
.header-copy {flex:1;min-width:0}
.kicker {font:9px var(--mono);color:var(--muted);letter-spacing:.12em;text-transform:uppercase;margin-bottom:4px}
.icon-button {width:38px;min-height:38px;padding:0;flex-shrink:0;border-radius:50%;background:transparent}
#select-mode {border-radius:22px;min-height:38px;padding:8px 16px}
#select-mode[aria-pressed="true"] {background:var(--fg);color:var(--surface);border-color:var(--fg)}
.folder-line {display:flex;align-items:center;gap:7px;margin-bottom:7px}
.folders {display:flex;gap:5px;overflow-x:auto;scrollbar-width:none;min-width:0;flex:1;padding:3px}
.folders::-webkit-scrollbar {display:none}
.folder {white-space:nowrap;flex-shrink:0;min-height:35px;border-radius:9px;padding:6px 10px;font-weight:600;font-size:12px;background:#e8e1d7;border-color:transparent}
.folder[aria-pressed="true"] {background:var(--fg);color:var(--surface);border-color:var(--fg)}
.folder svg {width:14px;height:14px}
.count {font:10px var(--mono);opacity:.7}
#new-folder {border:1px dashed var(--line);border-radius:9px;width:35px;min-height:35px;padding:0;background:transparent}
.tools {display:flex;align-items:center;justify-content:space-between;gap:7px;margin:2px 0 12px}
.library-context {min-width:0;flex:1;display:flex;align-items:baseline;gap:7px}
#folder-title {font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#photo-count {font:11px var(--mono);color:var(--muted);white-space:nowrap}
.tool-buttons {display:flex;gap:4px;align-items:center;min-width:0}
.filter-button {padding:6px 8px;min-height:32px;border-radius:8px;font-size:11px;font-weight:650;background:transparent;white-space:nowrap;max-width:200px;min-width:0}
.filter-button svg {width:14px;height:14px}
.filter-button.active {background:#fff5eb;border-color:#d5a28a;color:var(--accent-dark)}
.filter-label {overflow:hidden;text-overflow:ellipsis}
.text-button {background:none;border:0;padding:4px 4px;min-height:32px;color:var(--accent-dark);font-size:12px;font-weight:650;white-space:nowrap}
#clear-filters {padding:4px;min-height:32px;color:var(--muted)}
#clear-filters svg {width:14px;height:14px}
#remove-folder {width:31px;min-height:32px;border:0}
#remove-folder svg {width:17px;height:17px}
.day {margin-bottom:19px}
.day-header {display:flex;justify-content:space-between;align-items:center;margin:0 0 7px;gap:8px}
.day-header h2 {font-size:14px;letter-spacing:-.01em}
.day-actions {display:flex;align-items:center;gap:8px}
.day-actions .subtle {font:10px var(--mono)}
.day-select {display:none;padding:0 4px;min-height:27px;border:0;background:transparent;color:var(--accent-dark);font-size:11px}
.selecting .day-select {display:inline-flex}
.grid {display:grid;grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:4px}
.tile {
  position:relative;display:block;padding:0;overflow:hidden;background:#e3dbd0;
  border:0;border-radius:4px;aspect-ratio:1;color:white;text-align:left;min-height:0
}
.tile img {display:block;width:100%;height:100%;object-fit:cover}
.tile.selected {box-shadow:inset 0 0 0 2px var(--accent)}
.tile.selected::after {content:"";position:absolute;inset:0;border:2px solid var(--accent);border-radius:4px;pointer-events:none;background:#e34f3212}
.tile:focus-visible {outline-offset:1px}
.check {display:none;position:absolute;z-index:1;right:5px;top:5px;width:22px;height:22px;border:1.5px solid #fff;border-radius:50%;background:#1d1b1766;place-items:center;font-size:14px;line-height:1}
.selecting .check {display:grid}
.tile.selected .check {background:var(--accent);border-color:white}
.tile.selected .check::after {content:"✓"}
.tile-details {position:absolute;z-index:1;bottom:4px;left:4px;right:4px;display:flex;justify-content:space-between;align-items:center;font:9px var(--mono);white-space:nowrap;pointer-events:none}
.photo-time {visibility:hidden;background:#171410a0;padding:2px 3px;border-radius:3px}
.selecting .photo-time {visibility:visible}
.looks {background:#141310aa;padding:2px 4px;border-radius:4px;font-size:9px;margin-left:auto}
.empty {padding:42px 12px;border:1px dashed var(--line);border-radius:13px;text-align:center;color:var(--muted);font-size:14px;line-height:1.6}
.sticky {position:fixed;bottom:0;left:0;right:0;z-index:2;background:var(--surface);border-top:1px solid var(--line);box-shadow:0 -6px 25px #3a2c1b13;padding:11px 14px calc(11px + env(safe-area-inset-bottom));}
.sticky-inner {width:min(1040px,100%);margin:auto;display:flex;align-items:center;justify-content:space-between;gap:8px}
.sticky-actions {display:flex;gap:7px}
#selected-label {font-size:14px;font-weight:700;white-space:nowrap}
.sticky-actions button {min-height:43px}
.status {color:var(--muted);font-size:12px;line-height:1.5;margin:4px 0 12px}
.status:empty {display:none}
.status.error {color:var(--accent-dark)}
dialog {border:1px solid var(--line);border-radius:20px;background:var(--surface);color:var(--fg);padding:21px;width:min(440px,calc(100% - 24px));box-shadow:0 12px 70px #1d1b1740}
dialog::backdrop {background:#1d1b1777}
dialog h2 {font-size:20px;letter-spacing:-.03em;margin-bottom:10px}
dialog p {font-size:13px;line-height:1.6;margin:10px 0}
dialog label {margin-top:15px}
label {display:grid;gap:6px;font-size:12px;font-weight:600;color:var(--muted);min-width:0}
input,select {min-width:0;width:100%;max-width:100%;min-height:44px;background:var(--surface);border:1px solid var(--line);border-radius:9px;padding:8px;color:var(--fg);font-size:16px}
input[type="date"],input[type="time"] {min-inline-size:0}
.section-heading {display:flex;align-items:center;justify-content:space-between;gap:10px}
.dialog-actions {display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-top:20px}
#filter-dialog .section-heading {margin-bottom:4px}
#filter-dialog .section-heading h2 {margin:0}
#filter-dialog .filters {display:grid;grid-template-columns:1fr 1fr;gap:0 9px}
#filter-dialog .filters label:first-child {grid-column:1/-1}
#filter-dialog .dialog-actions {justify-content:space-between;align-items:center}
#filter-dialog .dialog-actions .primary {flex:1}
#filter-dialog .filter-help {font-size:12px;color:var(--muted);margin:4px 0 0}
#filter-dialog .filter-help.error {color:var(--accent-dark)}
#photo-dialog {width:min(720px,calc(100% - 20px));padding:14px}
#photo-dialog img {width:100%;max-height:65dvh;object-fit:contain;background:var(--bg);border-radius:9px}
#look-buttons {display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
#look-buttons button[aria-pressed="true"] {background:var(--fg);color:var(--surface)}
@media(max-width:520px) {
  main {padding:12px 10px 35px}
  .header {gap:8px;margin-bottom:8px}
  .grid {grid-template-columns:repeat(4,minmax(0,1fr));gap:3px}
  .tile {border-radius:3px}
  .tile.selected::after {border-radius:3px}
  .tile-details {font-size:9px}
  #filter-dialog {position:fixed;inset:auto 0 0;margin:0;width:100%;max-width:none;border-radius:22px 22px 0 0;border-bottom:0;padding:20px 17px calc(20px + env(safe-area-inset-bottom))}
  .filter-button {max-width:190px}
  .library-context {gap:5px}
}
@media(max-width:350px) {
  h1 {font-size:18px}
  .header .kicker {font-size:8px}
  .library-context {display:block}
  #folder-title {font-size:12px}
  .filter-button {max-width:150px}
  .tile-details {font-size:8px;left:3px;right:3px}
  .sticky-actions button {padding-inline:10px}
}
</style>
</head>
<body>
<main>
  <header class="header">
    <a class="button icon-button" href="/gallery" aria-label="Back to gallery" title="Gallery"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 5-7 7 7 7"/></svg></a>
    <div class="header-copy"><p class="kicker">Tiny Film Camera</p><h1>Photo library</h1></div>
    <button id="select-mode" aria-pressed="false">Select</button>
  </header>
  <section class="folder-line" aria-label="Folders">
    <div class="folders" id="folders" aria-label="Choose folder"></div>
    <button id="new-folder" aria-label="New folder" title="New folder"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button>
    <button class="icon-button" id="remove-folder" aria-label="Remove folder" title="Remove folder" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></svg></button>
  </section>
  <div class="tools">
    <div class="library-context">
      <h2 id="folder-title" class="visually-hidden">All photos</h2>
      <span id="photo-count">Loading…</span>
    </div>
    <div class="tool-buttons">
      <button class="filter-button" id="filter-button" aria-label="Filter by date and time" aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M7 12h10M10 17h4"/><circle cx="8" cy="7" r="1" fill="currentColor"/><circle cx="15" cy="12" r="1" fill="currentColor"/></svg><span class="filter-label" id="filter-label">Date &amp; time</span></button>
      <button class="text-button" id="clear-filters" aria-label="Clear filters" title="Clear filters" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button>
      <button class="text-button" id="select-all" hidden>Select all</button>
    </div>
  </div>
  <p class="status" id="status" aria-live="polite"></p>
  <div id="photo-grid"></div>
</main>
<div class="sticky" id="selection-bar" hidden>
  <div class="sticky-inner">
    <div><span id="selected-label" aria-live="polite">0 selected</span></div>
    <div class="sticky-actions"><button class="danger" id="delete-selected" disabled>Delete</button><button class="primary" id="move-selected" disabled>Move to…</button></div>
  </div>
</div>
<dialog id="filter-dialog" aria-labelledby="filter-title">
  <div class="section-heading"><h2 id="filter-title">Date &amp; time</h2><button class="icon-button" id="close-filter" aria-label="Close date and time filters"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></div>
  <p class="subtle">Narrow the library to a day or part of a day.</p>
  <div class="filters">
    <label>Capture date<input type="date" id="date"></label>
    <label>From time<input type="time" id="start"></label>
    <label>To time<input type="time" id="end"></label>
  </div>
  <p class="filter-help" id="filter-help">Camera local time · leave blank for any</p>
  <div class="dialog-actions"><button class="text-button" id="reset-draft">Reset</button><button class="primary" id="apply-filters">Show photos</button></div>
</dialog>
<dialog id="action-dialog" aria-labelledby="dialog-title">
  <h2 id="dialog-title"></h2>
  <p id="dialog-description"></p>
  <label id="new-name-label">Folder name<input id="new-name" maxlength="64" placeholder="e.g. December trip"></label>
  <label id="destination-label">Move to<select id="destination"></select></label>
  <p class="status error" id="dialog-error" aria-live="polite"></p>
  <div class="dialog-actions"><button id="cancel-action">Cancel</button><button class="primary" id="confirm-action">Confirm</button></div>
</dialog>
<dialog id="photo-dialog" aria-labelledby="photo-title">
  <div class="section-heading"><div><h2 id="photo-title">Photo</h2><p class="subtle" id="photo-date"></p></div><button id="close-photo" aria-label="Close photo">Close</button></div>
  <img id="large-photo" alt="Selected capture">
  <div id="look-buttons"></div>
</dialog>
<script>
"use strict";
const $ = id => document.getElementById(id);
let data = {folders:[],photos:[]}, current = "all", selecting = false, busy = false, action = null;
const selection = new Set();
let controlsReady = false;
const blankFilters = () => ({date:"", start:"", end:""});
let filters = blankFilters();
const text = (el, value) => { el.textContent = value; };
function status(message, error=false) {
  text($("status"), message); $("status").classList.toggle("error", error);
}
function makeButton(label, onClick, className="") {
  const button=document.createElement("button"); button.className=className;
  button.textContent=label; button.addEventListener("click",onClick); return button;
}
function matchesFolder(photo) {
  return current==="all" || (current==="unfiled" ? photo.folder===null : photo.folder===current);
}
function filtersValid(range) { return !range.start || !range.end || range.start <= range.end; }
function visiblePhotos(range=filters) {
  if (!filtersValid(range)) return [];
  return data.photos.filter(p => matchesFolder(p)
    && (!range.date || p.date===range.date)
    && (!range.start || p.time.slice(0,5)>=range.start)
    && (!range.end || p.time.slice(0,5)<=range.end));
}
function readDraft() { return {date:$("date").value, start:$("start").value, end:$("end").value}; }
function setDraft(range) { for(const id of ["date","start","end"]) $(id).value=range[id]; }
function renderFilter() {
  const parts=[];
  if(filters.date)parts.push(new Date(filters.date+"T12:00:00").toLocaleDateString(undefined,{day:"numeric",month:"short"}));
  if(filters.start&&filters.end)parts.push(filters.start+"–"+filters.end);
  else if(filters.start)parts.push("From "+filters.start);
  else if(filters.end)parts.push("Until "+filters.end);
  const active=parts.length>0;
  text($("filter-label"),parts.join(" · ")||"Date & time");
  $("filter-button").classList.toggle("active",active);
  $("filter-button").setAttribute("aria-label",active?"Filter by date and time: "+parts.join(", "):"Filter by date and time");
  $("clear-filters").hidden=!active;
}
function renderDraft() {
  const draft=readDraft(), valid=filtersValid(draft);
  const count=visiblePhotos(draft).length;
  text($("apply-filters"),"Show "+count+" photo"+(count===1?"":"s"));
  $("apply-filters").disabled=!valid;
  $("filter-help").classList.toggle("error",!valid);
  text($("filter-help"),valid?"Camera local time · leave blank for any":"From time must be before To time.");
}
function applySnapshot(snapshot) {
  data=snapshot; controlsReady=true;
  if (!["all","unfiled"].includes(current) && !data.folders.some(folder=>folder.id===current)) current="all";
  selection.clear(); render();
}
function renderFolders() {
  const entries = [{id:"all",name:"All photos",count:data.photos.length},
    {id:"unfiled",name:"Unfiled",count:data.photos.filter(p=>p.folder===null).length}, ...data.folders];
  const scroller=$("folders"), previousScroll=scroller.scrollLeft;
  scroller.replaceChildren();
  for (const folder of entries) {
    const button=makeButton(folder.name,()=>{current=folder.id;selecting=false;selection.clear();status("");render();},"folder");
    if(!["all","unfiled"].includes(folder.id)){
      const icon=document.createElementNS("http://www.w3.org/2000/svg","svg");
      icon.setAttribute("viewBox","0 0 24 24");icon.setAttribute("aria-hidden","true");
      const path=document.createElementNS("http://www.w3.org/2000/svg","path");path.setAttribute("d","M3 7V5h6l2 2h10v12H3z");icon.append(path);
      button.prepend(icon);
    }
    button.setAttribute("aria-pressed",String(current===folder.id));
    const counter=document.createElement("span");
    counter.className="count";counter.textContent=folder.count;
    button.append(counter);scroller.append(button);
  }
  scroller.scrollLeft=previousScroll;
  text($("folder-title"), entries.find(f=>f.id===current)?.name||"All photos");
  $("remove-folder").hidden=["all","unfiled"].includes(current);
}
function renderSelection() {
  document.body.classList.toggle("selecting",selecting);
  $("select-mode").setAttribute("aria-pressed",String(selecting));
  text($("select-mode"),selecting?"Done":"Select");
  $("select-all").hidden=!selecting; $("selection-bar").hidden=!selecting;
  $("delete-selected").disabled=$("move-selected").disabled=!selection.size||busy;
  $("select-mode").disabled=!controlsReady||busy;
  $("new-folder").disabled=!controlsReady||busy;
  $("remove-folder").disabled=busy;
  for(const id of ["filter-button","clear-filters"]) $(id).disabled=busy||!controlsReady;
  for(const button of $("folders").querySelectorAll("button")) button.disabled=busy;
  const visible=visiblePhotos();
  $("select-all").disabled=!visible.length||busy;
  text($("select-all"),visible.length&&selection.size===visible.length?"Clear all":"Select all");
  text($("selected-label"),selection.size+" selected");
  for (const button of $("photo-grid").querySelectorAll(".day-select")) {
    const photos=visible.filter(photo=>photo.date===button.dataset.date);
    const all=photos.length>0&&photos.every(photo=>selection.has(photo.id));
    text(button,all?"Deselect day":"Select day");
    button.setAttribute("aria-pressed",String(all));
    button.disabled=busy;
  }
  for (const tile of $("photo-grid").querySelectorAll(".tile")) {
    const selected=selection.has(tile.dataset.id);
    tile.classList.toggle("selected",selected);
    if (selecting) tile.setAttribute("aria-pressed",String(selected));
    else tile.removeAttribute("aria-pressed");
  }
}
function render() {
  renderFolders();renderFilter();
  const visible=visiblePhotos(), grid=$("photo-grid"); grid.replaceChildren();
  text($("photo-count"),controlsReady?visible.length+" photo"+(visible.length===1?"":"s"):"Loading…");
  if (!visible.length) {
    const empty=document.createElement("p");empty.className="empty";
    empty.textContent=controlsReady?"No photos here. Try a different folder or date.":"Loading photos…";
    grid.append(empty);
  }
  let lastDate="", row;
  const counts=new Map();
  for(const photo of visible) counts.set(photo.date,(counts.get(photo.date)||0)+1);
  for (const photo of visible) {
    if (photo.date!==lastDate) {
      const day=document.createElement("section");day.className="day";
      const header=document.createElement("div");header.className="day-header";
      const heading=document.createElement("h2");
      heading.textContent=new Date(photo.date+"T12:00:00").toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"});
      const count=document.createElement("span");count.className="subtle";
      count.textContent=counts.get(photo.date)+" photo"+(counts.get(photo.date)===1?"":"s");
      const dayActions=document.createElement("div");dayActions.className="day-actions";
      const dayButton=makeButton("Select day",()=>{
        const photos=visiblePhotos().filter(p=>p.date===photo.date);
        const all=photos.every(p=>selection.has(p.id));
        for(const p of photos){if(all)selection.delete(p.id);else selection.add(p.id);}
        renderSelection();
      },"day-select");dayButton.dataset.date=photo.date;dayButton.setAttribute("aria-label","Select or deselect photos from "+photo.date);
      dayActions.append(count,dayButton);header.append(heading,dayActions);row=document.createElement("div");row.className="grid";
      day.append(header,row);grid.append(day);lastDate=photo.date;
    }
    const tile=makeButton("",()=>{
      if (busy) return;
      if (!selecting) {openPhoto(photo);return;}
      if (selection.has(photo.id)) selection.delete(photo.id);else selection.add(photo.id);
      renderSelection();
    },"tile");
    tile.dataset.id=photo.id;
    tile.setAttribute("aria-label","Photo "+photo.date+" "+photo.time+(photo.looks.length>1?", "+photo.looks.length+" looks":""));
    const img=document.createElement("img");img.alt="";img.src=photo.thumbnail_url;img.loading="lazy";img.decoding="async";
    const check=document.createElement("span");check.className="check";check.setAttribute("aria-hidden","true");
    const detail=document.createElement("span");detail.className="tile-details";
    const time=document.createElement("span");time.className="photo-time";time.textContent=photo.time.slice(0,5);detail.append(time);
    if(photo.looks.length>1){const badge=document.createElement("span");badge.className="looks";badge.textContent="×"+photo.looks.length;detail.append(badge);}
    tile.append(img,check,detail);row.append(tile);
  }
  renderSelection();
}
function openPhoto(photo) {
  text($("photo-title"),"Photo");text($("photo-date"),photo.date+" · "+photo.time);
  const container=$("look-buttons");container.replaceChildren();
  photo.looks.forEach((look,i)=>{
    const name=look.photo_filter?.label||look.photo_filter?.name|| (i===0?"Original":"Look "+(i+1));
    const button=makeButton(name,()=>showLook(i));container.append(button);
  });
  function showLook(i){
    const look=photo.looks[i];$("large-photo").src=look.view_url;
    $("large-photo").alt=look.filename;
    [...container.children].forEach((button,index)=>button.setAttribute("aria-pressed",String(i===index)));
  }
  showLook(0);$("photo-dialog").showModal();
}
$("close-photo").addEventListener("click",()=>$("photo-dialog").close());
$("photo-dialog").addEventListener("close",()=>$("large-photo").removeAttribute("src"));
$("select-mode").addEventListener("click",()=>{selecting=!selecting;selection.clear();render();});
$("select-all").addEventListener("click",()=>{
  const visible=visiblePhotos();
  if(selection.size===visible.length)selection.clear();else visible.forEach(photo=>selection.add(photo.id));
  renderSelection();
});
$("filter-button").addEventListener("click",()=>{
  if(busy)return;
  setDraft(filters);renderDraft();$("filter-dialog").showModal();
});
$("close-filter").addEventListener("click",()=>$("filter-dialog").close());
for(const id of ["date","start","end"]) $(id).addEventListener("input",renderDraft);
$("reset-draft").addEventListener("click",()=>{setDraft(blankFilters());renderDraft();});
$("apply-filters").addEventListener("click",()=>{
  const draft=readDraft();if(!filtersValid(draft))return;
  filters=draft;selection.clear();status("");$("filter-dialog").close();render();
});
$("clear-filters").addEventListener("click",()=>{filters=blankFilters();selection.clear();status("");render();});
async function refresh() {
  try{
    const response=await fetch("/api/organizer");
    const result=await response.json();
    if(!response.ok)throw Error(result.error||"Could not load photos.");
    applySnapshot(result);
  }catch(error){status(error.message,true);controlsReady=false;renderSelection();}
}
function openAction(kind){
  if(busy||!controlsReady)return;
  action=kind;const count=selection.size;
  const name=data.folders.find(f=>f.id===current)?.name||"";
  text($("dialog-error"),"");$("new-name").value="";
  $("new-name-label").hidden=kind!=="create";
  $("destination-label").hidden=kind!=="move";
  $("confirm-action").classList.toggle("danger",kind==="delete");
  if(kind==="create"){
    text($("dialog-title"),"New folder");
    text($("dialog-description"),"Give your folder a name. Photos stay safely in the camera library.");
    text($("confirm-action"),"Create folder");
  }else if(kind==="move"){
    text($("dialog-title"),"Move "+count+" photo"+(count===1?"":"s"));
    text($("dialog-description"),"All saved looks stay together. Move to a folder or back to Unfiled.");
    const select=$("destination");select.replaceChildren();
    for(const folder of [{id:"",name:"Unfiled"},...data.folders,{id:"new",name:"+ New folder"}]){
      const option=document.createElement("option");option.value=folder.id;option.textContent=folder.name;select.append(option);
    }
    select.value=data.folders.find(folder=>folder.id!==current)?.id||"new";
    $("new-name-label").hidden=select.value!=="new";
    text($("confirm-action"),"Move photos");
  }else if(kind==="delete"){
    text($("dialog-title"),"Permanently delete "+count+" photo"+(count===1?"":"s")+"?");
    const files=data.photos.filter(p=>selection.has(p.id)).reduce((n,p)=>n+p.looks.length,0);
    text($("dialog-description"),"This removes "+files+" image file"+(files===1?"":"s")+", including saved looks and metadata, from the camera and every folder. This cannot be undone.");
    text($("confirm-action"),"Delete permanently");
  }else{
    text($("dialog-title"),"Remove folder?");
    text($("dialog-description"),"“"+name+"” will be removed. Its photos go back to Unfiled; no images are deleted.");
    text($("confirm-action"),"Remove folder");
  }
  $("action-dialog").showModal();
}
$("destination").addEventListener("change",()=>{$("new-name-label").hidden=$("destination").value!=="new";});
$("new-folder").addEventListener("click",()=>openAction("create"));
$("move-selected").addEventListener("click",()=>openAction("move"));
$("delete-selected").addEventListener("click",()=>openAction("delete"));
$("remove-folder").addEventListener("click",()=>openAction("remove_folder"));
$("cancel-action").addEventListener("click",()=>$("action-dialog").close());
$("action-dialog").addEventListener("cancel",event=>{if(busy)event.preventDefault();});
$("confirm-action").addEventListener("click",async()=>{
  if(busy)return;
  const keys=[...selection], destination=$("destination").value, name=$("new-name").value.trim();
  let payload={action};
  if(action==="create")payload.name=name;
  if(action==="move"){
    payload=destination==="new"?{action:"create",name,photos:keys}:{action:"move",folder:destination||null,photos:keys};
  }
  if(action==="remove_folder")payload.folder=current;
  if(action==="delete"){
    payload={action:"delete",photos:keys,confirmed:true,expected:{}};
    for(const photo of data.photos)if(selection.has(photo.id))payload.expected[photo.id]=photo.looks.map(l=>l.path).sort();
  }
  if(payload.action==="create"&&!name){text($("dialog-error"),"Enter a folder name.");return;}
  const previousAction=action;
  busy=true;$("confirm-action").disabled=$("cancel-action").disabled=true;renderSelection();
  try{
    const response=await fetch("/api/organizer",{method:"POST",headers:{"Content-Type":"application/json","X-Tiny-Film-Organizer":"1"},body:JSON.stringify(payload)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||"Could not complete the operation.");
    if(payload.action==="create"){current=result.folders.find(f=>f.name===name)?.id||"all";}
    if(previousAction==="remove_folder")current="unfiled";
    selecting=false;applySnapshot(result);$("action-dialog").close();
    status(previousAction==="delete"?"Deleted "+keys.length+" photo"+(keys.length===1?"":"s")+".":previousAction==="move"?"Moved "+keys.length+" photo"+(keys.length===1?"":"s")+".":previousAction==="create"?"Folder created.":"Folder removed; photos are Unfiled.");
  }catch(error){
    if(previousAction==="delete"){
      $("action-dialog").close();await refresh();status(error.message,true);
    }else{text($("dialog-error"),error.message);}
  }finally{
    busy=false;$("confirm-action").disabled=$("cancel-action").disabled=false;renderSelection();
  }
});
render();refresh();
</script>
</body>
</html>""".encode("utf-8")
