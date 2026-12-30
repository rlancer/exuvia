import { SignInError, authorizeUrl, parseStart, remember } from "./signin.js";

// How long the page has to have been in front before Continue works, so that
// a click meant for another window can't land on it.
const SETTLE = 1000;

const $ = (id) => document.getElementById(id);

function fail(e) {
  $("ask").hidden = true;
  $("problem").textContent =
    e instanceof SignInError ? e.message : "This browser does not let this page keep the sign-in. Allow site data for it and try again.";
  $("problem").hidden = false;
}

function show() {
  let request;
  try {
    request = parseStart(location.hash);
  } catch (e) {
    fail(e);
    return;
  }
  const { provider, hub } = request;
  $("provider").textContent = provider.name;
  $("account").textContent = provider.account;
  $("hub").textContent = hub.host;
  $("where").textContent = hub.local ? "exuvia on this computer" : "The exuvia at";
  $("owner").textContent = provider.name;
  $("warning").textContent = provider.warning ?? "";
  $("warning").hidden = !provider.warning;
  $("ask").hidden = false;

  const go = $("continue");
  let timer;
  const settle = () => {
    clearTimeout(timer);
    go.disabled = true;
    if (document.visibilityState === "visible" && document.hasFocus()) timer = setTimeout(() => (go.disabled = false), SETTLE);
  };
  for (const name of ["focus", "blur", "pageshow"]) window.addEventListener(name, settle);
  document.addEventListener("visibilitychange", settle);
  settle();

  go.addEventListener("click", (event) => {
    if (!event.isTrusted) return;
    try {
      remember(localStorage, request);
    } catch (e) {
      fail(e);
      return;
    }
    location.assign(authorizeUrl(request));
  });
}

// Another sign-in opened in the same tab changes only what follows the #.
window.addEventListener("hashchange", () => location.reload());
show();
