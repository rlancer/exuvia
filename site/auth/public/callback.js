import { SignInError, handBack } from "./signin.js";

const search = location.search;
// The code leaves the address bar and the history whatever happens next.
history.replaceState(null, "", location.pathname);
try {
  location.replace(handBack(localStorage, search));
} catch (e) {
  const p = document.getElementById("status");
  p.textContent = e instanceof SignInError ? e.message : "The sign-in could not be finished. Start it again from exuvia.";
  p.className = "problem";
}
