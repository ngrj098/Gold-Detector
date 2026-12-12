"use strict";
(function () {
  const messages = {
    bad: "Wrong username or password.",
    wait: "Too many failed attempts. Wait 5 minutes and try again.",
  };
  const code = new URLSearchParams(location.search).get("e");
  const box = document.getElementById("login-error");
  if (code && messages[code]) {
    box.textContent = messages[code];
    box.hidden = false;
    history.replaceState(null, "", location.pathname); // clean URL after showing the message
  }
  document.getElementById("username").focus();
})();
