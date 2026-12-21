// The new pattern page: drop a photo on the page to choose it.
// Plain JavaScript, no framework, no build step.
//
// Without this, a photo dropped anywhere but the small file button makes the browser open it
// in the tab instead. A drop anywhere on the page fills the file input and goes on to the
// settings, as choosing a file and pressing Next would.

(() => {
  "use strict";

  const form = document.querySelector("form.photo-upload");
  if (!form) return;
  const input = form.querySelector('input[type="file"]');
  const zone = form.querySelector(".drop-zone");

  const hasFiles = (e) => Array.from(e.dataTransfer?.types || []).includes("Files");
  let depth = 0; // dragenter and dragleave fire for every child element crossed

  document.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth++;
    zone.classList.add("is-dragging");
  });
  document.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); // without this the browser won't allow a drop here
    e.dataTransfer.dropEffect = "copy";
  });
  document.addEventListener("dragleave", (e) => {
    if (!hasFiles(e)) return;
    depth = Math.max(0, depth - 1);
    if (!depth) zone.classList.remove("is-dragging");
  });
  document.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    zone.classList.remove("is-dragging");
    const file = e.dataTransfer.files[0];
    if (!file) return;
    const files = new DataTransfer();
    files.items.add(file); // only the first, if several were dropped
    input.files = files.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    form.requestSubmit();
  });
})();
