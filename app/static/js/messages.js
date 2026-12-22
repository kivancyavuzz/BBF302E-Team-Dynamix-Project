/* Messages in the look of the application.

   1. Good news (.toast-note) hangs under the menu and leaves by itself. It
      waits while the pointer or the keyboard is on it. Warnings and errors are
      in the page and stay.
   2. A form with data-confirm asks before it is sent. The question is read as
      text, never as HTML, so a name with quotes cannot become script. */
(function () {
  document.querySelectorAll(".toast-note").forEach(function (note) {
    var wait = 4200 + note.textContent.trim().length * 45, timer;
    function leave() {
      clearTimeout(timer);
      note.classList.add("leaving");
      setTimeout(function () { note.remove(); }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 260);
    }
    function count() { clearTimeout(timer); timer = setTimeout(leave, wait); }
    function stay() { clearTimeout(timer); }
    note.querySelector("button").addEventListener("click", leave);
    note.addEventListener("pointerenter", stay);
    note.addEventListener("pointerleave", count);
    note.addEventListener("focusin", stay);
    note.addEventListener("focusout", count);
    count();
  });

  var ask = document.getElementById("ask"), waiting = null, agreed = null;
  if (!ask || !ask.showModal) { ask = null; }
  document.addEventListener("submit", function (event) {
    var form = event.target, question = form.dataset.confirm;
    if (!question || form === agreed) { agreed = null; return; }
    if (!ask) {
      if (!window.confirm(question)) { event.preventDefault(); }
      return;
    }
    event.preventDefault();
    var button = event.submitter || form.querySelector("button"), cut = question.indexOf("? ") + 1;
    var yes = ask.querySelector("[value=yes]"), danger = /danger/.test(button.className) || /^(delete|remove|reject|leave|deactivate)/i.test(button.textContent.trim());
    waiting = { form: form, button: button };
    ask.querySelector("h2").textContent = cut ? question.slice(0, cut) : question;
    ask.querySelector("p").textContent = cut ? question.slice(cut + 1) : "";
    ask.querySelector("p").hidden = !cut;
    yes.textContent = button.textContent.trim() || "Yes";
    yes.className = "btn " + (danger ? "btn-danger" : "btn-primary");
    ask.returnValue = "";
    ask.showModal();
    ask.querySelector("[value=no]").focus();
  });
  if (!ask) { return; }
  ask.addEventListener("click", function (event) { if (event.target === ask) { ask.close("no"); } });       /* beside the box */
  ask.addEventListener("close", function () {
    var was = waiting; waiting = null;
    if (!was || ask.returnValue !== "yes") { return; }
    agreed = was.form;
    was.form.requestSubmit(was.button.form === was.form ? was.button : undefined);
  });
})();
