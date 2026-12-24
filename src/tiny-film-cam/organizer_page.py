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
  color-scheme: light;
  --bg:#f3efe7; --surface:#fffdf8; --fg:#1d1b17; --muted:#706c63;
  --line:#d9d2c5; --accent:#e34f32; --accent-dark:#a82f1e;
  font-family:ui-monospace,"SFMono-Regular","SF Mono",Consolas,monospace;
}
* {box-sizing:border-box}
body {margin:0;background:radial-gradient(circle at 8% -8%,#f3b83f33,transparent 27rem),var(--bg);color:var(--fg)}
main {width:min(1080px,100%);margin:auto;padding:20px 20px 116px}
h1,h2,p {margin:0}
h1 {font-size:24px;font-weight:700;line-height:1.2}
h2 {font-size:15px}
a,button,input,select {font:inherit}
button,a {touch-action:manipulation}
button,.button {display:inline-flex;justify-content:center;align-items:center;gap:6px;min-height:42px;border:1px solid var(--line);border-radius:11px;background:var(--surface);color:var(--fg);padding:8px 13px;font-size:13px;cursor:pointer;text-decoration:none}
button:hover,.button:hover {border-color:var(--muted)}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible {outline:3px solid #4b78c2;outline-offset:2px}
button:disabled {opacity:.5;cursor:default}
[hidden] {display:none!important}
.primary {background:var(--accent);color:white;border-color:var(--accent);font-weight:700}
.danger {color:var(--accent-dark)}
.danger.primary {background:var(--accent-dark);color:white;border-color:var(--accent-dark)}
.subtle {color:var(--muted);font-size:12px;line-height:1.6}
.header {display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:24px}
.kicker {font-size:10px;color:var(--muted);letter-spacing:.13em;text-transform:uppercase;margin-bottom:7px}
.folder-head,.tools,.section-heading {display:flex;align-items:center;justify-content:space-between;gap:10px}
.folder-head {margin-bottom:10px}
.folders {display:flex;gap:8px;overflow-x:auto;padding:2px 3px 10px;scrollbar-width:thin}
.folder {display:flex;align-items:center;gap:8px;white-space:nowrap;flex-shrink:0}
.folder[aria-pressed="true"] {background:var(--fg);color:var(--surface);border-color:var(--fg)}
.count {font-size:10px;opacity:.75}
.controls {background:var(--surface);border:1px solid var(--line);border-radius:13px;padding:12px;margin:9px 0 18px}
.filters {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
label {display:grid;gap:5px;font-size:11px;color:var(--muted);min-width:0}
input,select {min-width:0;width:100%;max-width:100%;min-height:42px;background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:8px;color:var(--fg);font-size:13px}
input[type="date"],input[type="time"] {min-inline-size:0}
.controls-footer {display:flex;justify-content:space-between;gap:10px;align-items:center;margin-top:7px}
.text-button {background:none;border:0;padding:4px 0;min-height:32px;color:var(--accent-dark);font-size:12px;text-decoration:underline}
.tools {margin-bottom:14px;flex-wrap:wrap}
.tool-buttons {display:flex;gap:7px;align-items:center}
.day {margin-bottom:23px}
.day-header {display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:9px;gap:8px}
.grid {display:grid;grid-template-columns:repeat(auto-fill,minmax(124px,1fr));gap:7px}
.tile {position:relative;display:block;padding:0;overflow:hidden;background:#d9d2c5;border:2px solid transparent;border-radius:8px;aspect-ratio:1.1;color:white;text-align:left}
.tile img {display:block;width:100%;height:100%;object-fit:cover}
.tile.selected {border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}
.tile:focus-visible {outline-offset:1px}
.check {display:none;position:absolute;right:6px;top:6px;width:25px;height:25px;border:1.5px solid #fff;border-radius:50%;background:#1d1b17a0;place-items:center;font-size:16px;line-height:1}
.selecting .check {display:grid}
.tile.selected .check {background:var(--accent);border-color:white}
.tile.selected .check::after {content:"✓"}
.tile::before {content:"";position:absolute;inset:50% 0 0;background:linear-gradient(transparent,#0009)}
.tile-details {position:absolute;bottom:5px;left:6px;right:6px;display:flex;justify-content:space-between;align-items:center;font-size:10px;text-shadow:0 1px 3px black;white-space:nowrap}
.looks {background:#141310b0;padding:3px 5px;border-radius:6px}
.empty {padding:44px 12px;border:1px dashed var(--line);border-radius:13px;text-align:center;color:var(--muted);font-size:14px;line-height:1.6}
.sticky {position:fixed;bottom:0;left:0;right:0;z-index:2;background:var(--surface);border-top:1px solid var(--line);box-shadow:0 -6px 25px #3a2c1b13;padding:12px 16px calc(12px + env(safe-area-inset-bottom));}
.sticky-inner {width:min(1040px,100%);margin:auto;display:flex;align-items:center;justify-content:space-between;gap:8px}
.sticky-actions {display:flex;gap:7px}
#selected-label {font-size:13px;font-weight:700}
.status {color:var(--muted);font-size:12px;line-height:1.5;margin:12px 0}
.status.error {color:var(--accent-dark)}
dialog {border:1px solid var(--line);border-radius:16px;background:var(--surface);color:var(--fg);padding:20px;width:min(440px,calc(100% - 24px));box-shadow:0 12px 70px #1d1b1740}
dialog::backdrop {background:#1d1b1788}
dialog h2 {font-size:18px;margin-bottom:10px}
dialog p {font-size:13px;line-height:1.6;margin:10px 0}
dialog label {margin-top:15px}
.dialog-actions {display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-top:20px}
#photo-dialog {width:min(720px,calc(100% - 20px));padding:12px}
#photo-dialog img {width:100%;max-height:65dvh;object-fit:contain;background:var(--bg);border-radius:9px}
#look-buttons {display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
#look-buttons button[aria-pressed="true"] {background:var(--fg);color:var(--surface)}
@media(max-width:520px) {
  main {padding:16px 12px 110px}
  .header {margin-bottom:18px}
  .grid {grid-template-columns:repeat(3,minmax(0,1fr));gap:5px}
  .filters {grid-template-columns:1fr 1fr}
  .filters label:first-child {grid-column:1/-1}
  .tile-details {font-size:9px;left:4px;right:4px}
  .look-count {display:none}
}
</style>
</head>
<body>
<main>
  <header class="header">
    <div><p class="kicker">Suv's Tiny Film Camera</p><h1>Organize</h1></div>
    <a class="button" href="/gallery" aria-label="Back to gallery">‹ Gallery</a>
  </header>
  <section aria-label="Folders">
    <div class="folder-head"><h2>Folders</h2><button id="new-folder">+ New folder</button></div>
    <div class="folders" id="folders" aria-label="Choose folder"></div>
    <p class="subtle">Folders organize your photos without changing the original files or saved looks.</p>
  </section>
  <section class="controls" aria-label="Filter photos">
    <div class="filters">
      <label>Capture date<input type="date" id="date"></label>
      <label>From time<input type="time" id="start"></label>
      <label>To time<input type="time" id="end"></label>
    </div>
    <div class="controls-footer"><span class="subtle">Camera local time · blank means any</span><button class="text-button" id="clear-filters">Reset</button></div>
  </section>
  <div class="tools">
    <div>
      <h2 id="folder-title">All photos</h2>
      <p class="subtle" id="photo-count">Loading…</p>
    </div>
    <div class="tool-buttons">
      <button class="text-button danger" id="remove-folder" hidden>Remove folder</button>
      <button id="select-all" hidden>Select all</button>
      <button class="primary" id="select-mode" aria-pressed="false">Select</button>
    </div>
  </div>
  <p class="status" id="status" aria-live="polite"></p>
  <div id="photo-grid"></div>
</main>
<div class="sticky" id="selection-bar" hidden>
  <div class="sticky-inner">
    <div><span id="selected-label" aria-live="polite">0 selected</span><p class="subtle">Includes saved looks</p></div>
    <div class="sticky-actions"><button class="danger" id="delete-selected" disabled>Delete</button><button class="primary" id="move-selected" disabled>Move to…</button></div>
  </div>
</div>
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
function filtersValid() { return !$("start").value || !$("end").value || $("start").value <= $("end").value; }
function visiblePhotos() {
  if (!filtersValid()) return [];
  return data.photos.filter(p => matchesFolder(p)
    && (!$("date").value || p.date===$("date").value)
    && (!$("start").value || p.time.slice(0,5)>=$("start").value)
    && (!$("end").value || p.time.slice(0,5)<=$("end").value));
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
  for(const id of ["date","start","end","clear-filters"]) $(id).disabled=busy;
  for(const button of $("folders").querySelectorAll("button")) button.disabled=busy;
  const visible=visiblePhotos();
  $("select-all").disabled=!visible.length||busy;
  text($("select-all"),visible.length&&selection.size===visible.length?"Clear all":"Select all");
  text($("selected-label"),selection.size+" selected");
  for (const tile of $("photo-grid").querySelectorAll(".tile")) {
    const selected=selection.has(tile.dataset.id);
    tile.classList.toggle("selected",selected);
    if (selecting) tile.setAttribute("aria-pressed",String(selected));
    else tile.removeAttribute("aria-pressed");
  }
}
function render() {
  renderFolders();
  const visible=visiblePhotos(), grid=$("photo-grid"); grid.replaceChildren();
  text($("photo-count"),visible.length+" photo"+(visible.length===1?"":"s")+" · "+(selecting?"Tap to select":"Tap to view"));
  if (!filtersValid() || !visible.length) {
    const empty=document.createElement("p");empty.className="empty";
    empty.textContent=!filtersValid()?"From time must be before To time.": controlsReady?"No photos here. Try a different folder or time range.":"Loading photos…";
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
      heading.textContent=new Date(photo.date+"T12:00:00").toLocaleDateString(undefined,{day:"numeric",month:"long",year:"numeric"});
      const count=document.createElement("span");count.className="subtle";
      count.textContent=counts.get(photo.date)+" photo"+(counts.get(photo.date)===1?"":"s");
      header.append(heading,count);row=document.createElement("div");row.className="grid";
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
    const time=document.createElement("span");time.textContent=photo.time.slice(0,5);detail.append(time);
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
for(const id of ["date","start","end"]) $(id).addEventListener("change",()=>{selection.clear();status("");render();});
$("clear-filters").addEventListener("click",()=>{for(const id of ["date","start","end"])$(id).value="";selection.clear();status("");render();});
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
