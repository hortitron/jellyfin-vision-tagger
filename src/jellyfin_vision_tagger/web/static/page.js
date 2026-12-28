// The status asks the program every second. When nobody answers, the page says so instead of staying silent.
function showOffline(isOffline) {
  document.getElementById("offline").hidden = !isOffline;
}

// Tab in an empty field takes the path it offers. The cursor stays, so the path can be corrected or sent with Enter.
function takeOffer(event) {
  const field = event.target;
  const isPlainTab = event.key === "Tab" && !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey;
  if (!isPlainTab || !field.matches("input[data-offer]") || field.value || !field.placeholder) {
    return;
  }
  event.preventDefault();
  field.value = field.placeholder;
}

// The last line of the language list opens a field for a language that is not in the list.
function showOwnLanguage(event) {
  const list = event.target;
  if (!list.matches("select[data-other]")) {
    return;
  }
  const field = list.nextElementSibling;
  const isOther = list.value === "";
  field.hidden = !isOther;
  field.required = isOther;
  if (isOther) {
    field.focus();
  } else {
    field.value = "";
  }
}

// Another set or text opens as soon as it is chosen. A changed text is not thrown away silently.
function openChosenText(event) {
  const form = event.target.closest("form[data-opens-at-once]");
  if (!form) {
    return;
  }
  const editor = document.getElementById("prompt-text");
  const isChanged = editor.value !== editor.defaultValue;
  if (isChanged && !window.confirm(form.dataset.opensAtOnce)) {
    form.reset();
    return;
  }
  form.requestSubmit();
}

// The form of a new job says how many videos it is going to describe.
function countVideos() {
  const form = document.querySelector(".new-job");
  if (!form) {
    return;
  }
  const isWholeLibrary = form.elements.scope.value === "all";
  const isAgain = form.elements.redo.checked;
  let count = 0;
  for (const folder of form.querySelectorAll("#folders input")) {
    if (isWholeLibrary || folder.checked) {
      count += Number(folder.dataset.new);
      count += isAgain ? Number(folder.dataset.ours) : 0;
    }
  }
  document.getElementById("video-count").textContent = count;
}

document.addEventListener("DOMContentLoaded", countVideos);
document.addEventListener("change", countVideos);
document.addEventListener("change", openChosenText);
document.addEventListener("htmx:afterSettle", countVideos);
document.addEventListener("keydown", takeOffer);
document.addEventListener("change", showOwnLanguage);
document.addEventListener("htmx:sendError", () => showOffline(true));
document.addEventListener("htmx:afterOnLoad", () => showOffline(false));
