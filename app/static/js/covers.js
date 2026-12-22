/* Opens a trip card into the trip page (and back) with a view transition.

   The cover of the trip page is always named "trip-cover" (theme.css). On
   My trips only the card of the trip that is opened, or was just left, gets
   the same name for the moment of the change, so the browser moves that one
   picture. This file is loaded in <head>: both events must be heard before
   the page is first drawn. */
(function () {
  function tripOf(url) {
    var match = url && new URL(url).pathname.match(/^\/trips\/(\d+)$/);
    return match && match[1];
  }
  function nameCard(id, transition) {
    var cover = id && document.querySelector('[data-trip="' + id + '"] .cover > img');
    if (!cover) { return; }
    cover.style.viewTransitionName = "trip-cover";
    function clear() { cover.style.viewTransitionName = ""; }
    transition.finished.then(clear, clear);
  }
  /* Without a transition the trip page plays the reveal, but not again after
     a reload or a change on the same page. */
  function reveal() {
    var entry = performance.getEntriesByType("navigation")[0];
    var again = (entry && entry.type !== "navigate") || location.hash || document.referrer === location.href;
    if (!again) { document.documentElement.classList.add("opens"); }
  }

  window.addEventListener("pageswap", function (event) {
    if (event.viewTransition && event.activation) { nameCard(tripOf(event.activation.entry.url), event.viewTransition); }
  });
  if (!("onpagereveal" in window)) { reveal(); return; }
  window.addEventListener("pagereveal", function (event) {
    if (!event.viewTransition) { reveal(); return; }
    var from = window.navigation && navigation.activation && navigation.activation.from;
    if (!from) { return; }
    nameCard(tripOf(from.url), event.viewTransition);
    /* The glass on the cover fades only when the trip page is entered or left,
       not when a form on it brings the same page back. */
    var was = tripOf(from.url), is = tripOf(location.href);
    if (was !== is) { document.documentElement.classList.add(is ? "enters" : "leaves"); }
  });
})();
