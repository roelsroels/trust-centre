const form = document.querySelector("#ask-form");
const button = form.querySelector("button");
const progress = document.querySelector("#ask-progress");

form.addEventListener("submit", () => {
  button.disabled = true;
  progress.textContent = "Looking through your documents…";
});
window.addEventListener("pageshow", () => {
  button.disabled = false;
  progress.textContent = "";
});
